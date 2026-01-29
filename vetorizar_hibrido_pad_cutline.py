#!/usr/bin/env python3
# -*- coding: utf-8 -*-
#
# vetorizar_hibrido_pad_cutline.py
#
# Gera PNG padded + SVG (PNG embutido) + cutline/borda vetorial.
# Exporta PDF/EPS via Inkscape e cria ZIP/manifesto.
#
# FIXES IMPORTANTES:
# 1) SVG: nada de "mm" em atributos internos (<image>, <circle>, <ellipse>, stroke-width).
#    Apenas o <svg> externo tem width/height em mm. Dentro, tudo unitless em unidades do viewBox (mm).
# 2) Anti-halo (Atril/Poppler): opcionalmente "alpha_matte" pinta RGB de pixels transparentes com branco,
#    mantendo o alpha, reduzindo o quadrado/linha tênue em volta do raster ao interpolar.
# 3) Argparse: --cutline/--border/--pdf/--zip etc aceitam:
#      - flag sem argumento => liga (1)
#      - argumento 0/1 => força estado
# 4) Alias: --no-border desativa borda (equivalente a --border 0)
#
# Autor: Gustavo de Tarso
# Licença: GPL-3.0-or-later

import argparse
import base64
import json
import os
import re
import shutil
import subprocess
import sys
import time
import zipfile
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple


# ----------------------------
# Defaults (sobrescritos por preset e/ou CLI)
# ----------------------------
DEFAULTS: Dict[str, Any] = {
    "mode": "sticker",
    "sizes": [],

    # raster
    "png_dpi": 600,
    "bg_fuzz": 10,          # tolerância para remover branco
    "flatten": False,       # achata alpha contra branco (sem transparência)

    # anti-halo (Atril/Poppler) mantendo transparência
    "alpha_matte": True,
    "alpha_matte_color": "white",

    # cutline
    "cutline": True,
    "cutline_layer_name": "CutContour",
    "cutline_color": "#FF00FF",
    "cutline_mm": 0.25,
    "cutline_shape": "auto",         # auto|auto_geom|circle|ellipse
    "cutline_margin_mm": 3.0,
    "circle_tolerance_ratio": 0.03,

    # border
    "border": True,
    "border_layer_name": "BORDER_WHITE",
    "border_color": "#FFFFFF",
    "border_mm": 2.5,

    # export
    "pdf": True,
    "eps": False,
    "zip": True,

    # fundo no export do PDF/EPS (opcional)
    # "transparent" mantém; "white" força fundo branco no export (quando aplicável)
    "pdf_background": "transparent",

    "debug": False,
}

VALID_UNITS = {"mm", "cm", "m", "in"}
SIZE_RE = re.compile(
    r"^\s*([0-9]+(?:\.[0-9]+)?)\s*(mm|cm|m|in)\s*x\s*([0-9]+(?:\.[0-9]+)?)\s*(mm|cm|m|in)\s*$",
    re.I
)


# ----------------------------
# Helpers
# ----------------------------
def die(msg: str, code: int = 1) -> None:
    print(f"ERRO: {msg}", file=sys.stderr)
    sys.exit(code)


def dbg(cfg: Dict[str, Any], msg: str) -> None:
    if bool(cfg.get("debug", False)):
        print(f"[DEBUG] {msg}")


def have_bin(name: str) -> bool:
    from shutil import which
    return which(name) is not None


def run(cmd: List[str], check: bool = True) -> subprocess.CompletedProcess:
    return subprocess.run(cmd, check=check)


def ensure_dir(p: Path) -> None:
    p.mkdir(parents=True, exist_ok=True)


def write_text(path: Path, content: str) -> None:
    path.write_text(content, encoding="utf-8")


def read_text(path: Path) -> str:
    return path.read_text(encoding="utf-8", errors="replace")


def merge_config(base: Dict[str, Any], override: Dict[str, Any]) -> Dict[str, Any]:
    out = dict(base)
    for k, v in override.items():
        out[k] = v
    return out


def to_mm(val: float, unit: str) -> float:
    u = unit.lower()
    if u == "mm":
        return val
    if u == "cm":
        return val * 10.0
    if u == "m":
        return val * 1000.0
    if u == "in":
        return val * 25.4
    die(f"Unidade desconhecida: {unit}")
    return val


def parse_size_to_mm(size_str: str) -> Tuple[float, float]:
    m = SIZE_RE.match(size_str)
    if not m:
        die(f"Tamanho inválido: '{size_str}'. Use ex: 7cmx7cm, 70mmx50mm, 2inx3in.")
    w = float(m.group(1))
    uw = m.group(2).lower()
    h = float(m.group(3))
    uh = m.group(4).lower()
    if uw not in VALID_UNITS or uh not in VALID_UNITS:
        die(f"Unidade inválida em '{size_str}'. Use mm, cm, m ou in.")
    return (to_mm(w, uw), to_mm(h, uh))


# ----------------------------
# Presets
# ----------------------------
def load_presets_json(path: Path) -> Dict[str, Any]:
    if not path.exists():
        die(f"Arquivo de presets não encontrado: {path}")
    try:
        data = json.loads(read_text(path))
    except Exception as e:
        die(f"Falha lendo JSON: {e}")
    if not isinstance(data, dict):
        die("presets.json inválido: raiz não é objeto.")
    if "presets" not in data or not isinstance(data["presets"], dict):
        die("presets.json inválido: campo 'presets' ausente ou inválido.")
    return data


def list_presets(preset_data: Dict[str, Any]) -> None:
    presets = preset_data.get("presets", {})
    print("Presets disponíveis:")
    for k in sorted(presets.keys()):
        mode = presets[k].get("mode", "?")
        sizes = presets[k].get("sizes", [])
        print(f"  - {k}  (mode={mode}, sizes={sizes})")


# ----------------------------
# ImageMagick / Inkscape
# ----------------------------
def magick_cmd() -> str:
    if have_bin("magick"):
        return "magick"
    if have_bin("convert"):
        return "convert"
    die("ImageMagick não encontrado (magick/convert). Instale o ImageMagick.")
    return "magick"


def inkscape_exists() -> None:
    if not have_bin("inkscape"):
        die("Inkscape não encontrado no PATH. Instale o inkscape.")


def mm_to_px(mm: float, dpi: int) -> int:
    return int(round((mm / 25.4) * dpi))


def remove_bg_white(inp_img: Path, out_png: Path, fuzz_pct: int, flatten: bool, cfg: Dict[str, Any]) -> None:
    """
    Remove branco (e near-white) -> transparência via ImageMagick.
    Se flatten=True, achata em fundo branco (remove alpha).
    """
    cmd = magick_cmd()
    fuzz = max(0, min(100, int(fuzz_pct)))

    base = ["magick", "convert"] if cmd == "magick" else ["convert"]
    pipeline = base + [
        str(inp_img),
        "-fuzz", f"{fuzz}%",
        "-transparent", "white",
    ]
    if flatten:
        pipeline += ["-background", "white", "-alpha", "remove", "-alpha", "off"]

    pipeline += [str(out_png)]
    dbg(cfg, f"IM remove_bg: {' '.join(pipeline)}")
    run(pipeline)


def make_padded_png(
    inp_png: Path,
    out_png: Path,
    size_mm_w: float,
    size_mm_h: float,
    dpi: int,
    margin_mm: float,
    cfg: Dict[str, Any],
) -> Tuple[int, int]:
    """
    Cria PNG final com canvas exato (size_mm_w x size_mm_h) no dpi informado.
    A arte é redimensionada para caber na área interna (retângulo descontando margin_mm).
    """
    cmd = magick_cmd()
    base = ["magick", "convert"] if cmd == "magick" else ["convert"]

    W_px = mm_to_px(size_mm_w, dpi)
    H_px = mm_to_px(size_mm_h, dpi)

    inner_w_mm = max(0.1, size_mm_w - 2.0 * margin_mm)
    inner_h_mm = max(0.1, size_mm_h - 2.0 * margin_mm)
    inner_W = mm_to_px(inner_w_mm, dpi)
    inner_H = mm_to_px(inner_h_mm, dpi)

    ensure_dir(out_png.parent)

    pipeline = base + [
        str(inp_png),
        "-resize", f"{inner_W}x{inner_H}",
        "-gravity", "center",
        "-background", "none",
        "-extent", f"{W_px}x{H_px}",
        "-units", "PixelsPerInch",
        "-density", str(dpi),
        str(out_png),
    ]
    dbg(cfg, f"IM padded: {' '.join(pipeline)}")
    run(pipeline)
    return (W_px, H_px)


def matte_alpha_rgb(png_path: Path, matte: str, cfg: Dict[str, Any]) -> None:
    """
    Mantém o alpha original, mas substitui o RGB dos pixels transparentes pela cor matte.
    (In-place)
    """
    cmd = magick_cmd()
    base = ["magick", "convert"] if cmd == "magick" else ["convert"]

    tmp_rgb = png_path.with_suffix(".rgb_tmp.png")
    tmp_a = png_path.with_suffix(".a_tmp.png")
    tmp_out = png_path.with_suffix(".matte_tmp.png")

    run(base + [str(png_path), "-alpha", "extract", str(tmp_a)])
    run(base + [str(png_path), "-background", matte, "-alpha", "remove", "-alpha", "off", str(tmp_rgb)])
    run(base + [str(tmp_rgb), str(tmp_a), "-alpha", "off", "-compose", "copy_opacity", "-composite", str(tmp_out)])

    shutil.move(str(tmp_out), str(png_path))
    try:
        tmp_rgb.unlink(missing_ok=True)
        tmp_a.unlink(missing_ok=True)
    except Exception:
        pass

    dbg(cfg, f"alpha_matte aplicado: {png_path.name} matte={matte}")


# ----------------------------
# Cutline shape decision
# ----------------------------
def choose_circle_or_ellipse(w_mm: float, h_mm: float, tol_ratio: float) -> str:
    if w_mm <= 0 or h_mm <= 0:
        return "ellipse"
    ratio = abs(w_mm - h_mm) / max(w_mm, h_mm)
    return "circle" if ratio <= tol_ratio else "ellipse"


def build_cut_shape(cfg: Dict[str, Any], width_mm: float, height_mm: float) -> str:
    shape = str(cfg.get("cutline_shape", "auto")).lower()
    if shape in {"circle", "ellipse"}:
        return shape
    if shape == "auto_geom":
        return choose_circle_or_ellipse(width_mm, height_mm, float(cfg.get("circle_tolerance_ratio", 0.03)))
    return choose_circle_or_ellipse(width_mm, height_mm, float(cfg.get("circle_tolerance_ratio", 0.03)))


# ----------------------------
# SVG builder
# ----------------------------
def svg_embed_png_base64(png_path: Path) -> str:
    data = png_path.read_bytes()
    b64 = base64.b64encode(data).decode("ascii")
    return f"data:image/png;base64,{b64}"


def build_svg(out_svg: Path, embedded_png: Path, size_mm_w: float, size_mm_h: float, cfg: Dict[str, Any]) -> None:
    """
    - <svg> externo: width/height em mm
    - viewBox: unitless
    - internos: unitless (sem "mm")
    """
    def fmt(v: float) -> str:
        s = f"{v:.6f}".rstrip("0").rstrip(".")
        return s if s else "0"

    def inset_radius(r: float, stroke: float) -> float:
        return max(0.0, r - (stroke / 2.0))

    href = svg_embed_png_base64(embedded_png)

    img_tag = f"""
  <image x="0" y="0" width="{fmt(size_mm_w)}" height="{fmt(size_mm_h)}"
         preserveAspectRatio="none"
         href="{href}"
         xlink:href="{href}" />
""".rstrip()

    overlays: List[str] = []

    # border
    if bool(cfg.get("border", False)):
        border_mm = float(cfg.get("border_mm", 2.5))
        border_color = str(cfg.get("border_color", "#FFFFFF"))
        border_layer = str(cfg.get("border_layer_name", "BORDER_WHITE"))

        shape = build_cut_shape(cfg, size_mm_w, size_mm_h)
        cx, cy = size_mm_w / 2.0, size_mm_h / 2.0

        if shape == "circle":
            base_r = min(size_mm_w, size_mm_h) / 2.0
            r = inset_radius(base_r, border_mm)
            el = (f'<circle cx="{fmt(cx)}" cy="{fmt(cy)}" r="{fmt(r)}" '
                  f'fill="none" stroke="{border_color}" stroke-width="{fmt(border_mm)}" />')
        else:
            base_rx, base_ry = size_mm_w / 2.0, size_mm_h / 2.0
            rx = inset_radius(base_rx, border_mm)
            ry = inset_radius(base_ry, border_mm)
            el = (f'<ellipse cx="{fmt(cx)}" cy="{fmt(cy)}" rx="{fmt(rx)}" ry="{fmt(ry)}" '
                  f'fill="none" stroke="{border_color}" stroke-width="{fmt(border_mm)}" />')

        overlays.append(f"""
  <g id="{border_layer}">
    {el}
  </g>
""".rstrip())

    # cutline
    if bool(cfg.get("cutline", False)):
        cut_mm = float(cfg.get("cutline_mm", 0.25))
        cut_color = str(cfg.get("cutline_color", "#FF00FF"))
        cut_layer = str(cfg.get("cutline_layer_name", "CutContour"))

        shape = build_cut_shape(cfg, size_mm_w, size_mm_h)
        cx, cy = size_mm_w / 2.0, size_mm_h / 2.0

        if shape == "circle":
            base_r = min(size_mm_w, size_mm_h) / 2.0
            r = inset_radius(base_r, cut_mm)
            el = (f'<circle cx="{fmt(cx)}" cy="{fmt(cy)}" r="{fmt(r)}" '
                  f'fill="none" stroke="{cut_color}" stroke-width="{fmt(cut_mm)}" />')
        else:
            base_rx, base_ry = size_mm_w / 2.0, size_mm_h / 2.0
            rx = inset_radius(base_rx, cut_mm)
            ry = inset_radius(base_ry, cut_mm)
            el = (f'<ellipse cx="{fmt(cx)}" cy="{fmt(cy)}" rx="{fmt(rx)}" ry="{fmt(ry)}" '
                  f'fill="none" stroke="{cut_color}" stroke-width="{fmt(cut_mm)}" />')

        overlays.append(f"""
  <g id="{cut_layer}">
    {el}
  </g>
""".rstrip())

    svg = f"""<?xml version="1.0" encoding="UTF-8"?>
<svg xmlns="http://www.w3.org/2000/svg"
     xmlns:xlink="http://www.w3.org/1999/xlink"
     width="{fmt(size_mm_w)}mm" height="{fmt(size_mm_h)}mm"
     viewBox="0 0 {fmt(size_mm_w)} {fmt(size_mm_h)}">
{img_tag}
{os.linesep.join(overlays)}
</svg>
"""
    write_text(out_svg, svg)


# ----------------------------
# Inkscape export
# ----------------------------
def inkscape_export(svg_path: Path, out_pdf: Optional[Path], out_eps: Optional[Path], cfg: Dict[str, Any]) -> List[Path]:
    inkscape_exists()
    out_files: List[Path] = []

    def _try(cmd: List[str]) -> bool:
        try:
            run(cmd, check=True)
            return True
        except subprocess.CalledProcessError:
            return False

    bg_args: List[str] = []
    if str(cfg.get("pdf_background", "transparent")).lower() == "white":
        bg_args = ["--export-background=white", "--export-background-opacity=1"]

    if out_pdf is not None:
        ensure_dir(out_pdf.parent)
        cmd1 = [
            "inkscape", str(svg_path),
            "--export-type=pdf",
            "--export-area-page",
            *bg_args,
            "--export-filename", str(out_pdf),
        ]
        dbg(cfg, f"Inkscape PDF: {' '.join(cmd1)}")
        if not _try(cmd1):
            cmd2 = ["inkscape", str(svg_path), "--export-area-page", *bg_args, "--export-filename", str(out_pdf)]
            dbg(cfg, f"Inkscape PDF fallback: {' '.join(cmd2)}")
            run(cmd2)
        out_files.append(out_pdf)

    if out_eps is not None:
        ensure_dir(out_eps.parent)
        cmd1 = [
            "inkscape", str(svg_path),
            "--export-type=eps",
            "--export-area-page",
            *bg_args,
            "--export-filename", str(out_eps),
        ]
        dbg(cfg, f"Inkscape EPS: {' '.join(cmd1)}")
        if not _try(cmd1):
            cmd2 = ["inkscape", str(svg_path), "--export-type=eps", *bg_args, "--export-filename", str(out_eps)]
            dbg(cfg, f"Inkscape EPS fallback: {' '.join(cmd2)}")
            run(cmd2)
        out_files.append(out_eps)

    return out_files


# ----------------------------
# Manifesto / ZIP
# ----------------------------
def build_manifest(cfg: Dict[str, Any], inp: Path, out_dir: Path, outputs: List[Path]) -> str:
    lines = []
    lines.append("Manifesto — Vetorizador Híbrido (PNG embutido + cutline/borda vetorial)")
    lines.append("Autor: Gustavo de Tarso")
    lines.append("Licença: GPL-3.0-or-later (software)")
    lines.append("")
    lines.append(f"Entrada: {inp}")
    lines.append(f"Saída: {out_dir}")
    lines.append("")
    lines.append("Config (após merge defaults->preset->CLI):")
    for k in sorted(cfg.keys()):
        lines.append(f"  - {k}: {cfg[k]}")
    lines.append("")
    lines.append("Arquivos gerados:")
    for p in outputs:
        lines.append(f"  - {p.name}")
    lines.append("")
    return "\n".join(lines)


def make_zip(zip_path: Path, files: List[Path]) -> None:
    ensure_dir(zip_path.parent)
    with zipfile.ZipFile(zip_path, "w", compression=zipfile.ZIP_DEFLATED) as z:
        for f in files:
            if f.exists():
                z.write(f, arcname=f.name)


# ----------------------------
# Core processing
# ----------------------------
def process_one_size(inp: Path, out_dir: Path, size_str: str, cfg: Dict[str, Any]) -> List[Path]:
    w_mm, h_mm = parse_size_to_mm(size_str)

    dpi = int(cfg.get("png_dpi", 600))
    fuzz = int(cfg.get("bg_fuzz", 10))
    flatten = bool(cfg.get("flatten", False))

    margin_mm = float(cfg.get("cutline_margin_mm", 0.0)) if bool(cfg.get("cutline", False)) else 0.0

    stem = inp.stem
    safe_size = size_str.replace(" ", "").lower().replace("×", "x")
    base_name = f"{stem}_{safe_size}"

    work_dir = out_dir / "_work"
    ensure_dir(work_dir)

    # 1) remove fundo branco
    pre_png = work_dir / f"{base_name}__nobg.png"
    remove_bg_white(inp, pre_png, fuzz_pct=fuzz, flatten=flatten, cfg=cfg)

    # 2) PNG padded final (canvas exato)
    out_png = out_dir / f"{base_name}_padded.png"
    make_padded_png(
        inp_png=pre_png,
        out_png=out_png,
        size_mm_w=w_mm,
        size_mm_h=h_mm,
        dpi=dpi,
        margin_mm=margin_mm,
        cfg=cfg,
    )

    # 3) anti-halo mantendo alpha (só se não estiver flatten)
    if (not flatten) and bool(cfg.get("alpha_matte", True)):
        matte = str(cfg.get("alpha_matte_color", "white"))
        matte_alpha_rgb(out_png, matte=matte, cfg=cfg)

    # 4) SVG embutindo o PNG final
    out_svg = out_dir / f"{stem}_{cfg.get('mode','sticker')}_{safe_size}.svg"
    build_svg(out_svg=out_svg, embedded_png=out_png, size_mm_w=w_mm, size_mm_h=h_mm, cfg=cfg)

    # 5) export PDF/EPS
    out_pdf = out_dir / f"{stem}_{cfg.get('mode','sticker')}_{safe_size}.pdf" if bool(cfg.get("pdf", True)) else None
    out_eps = out_dir / f"{stem}_{cfg.get('mode','sticker')}_{safe_size}.eps" if bool(cfg.get("eps", False)) else None
    exports = inkscape_export(out_svg, out_pdf, out_eps, cfg)

    outputs = [out_png, out_svg] + exports

    if not bool(cfg.get("debug", False)):
        shutil.rmtree(work_dir, ignore_errors=True)

    return outputs


def apply_overrides(cfg: Dict[str, Any], args: argparse.Namespace) -> Dict[str, Any]:
    out = dict(cfg)

    # strings / lists
    if args.mode:
        out["mode"] = args.mode
    if args.sizes:
        out["sizes"] = args.sizes

    # numeric
    if args.png_dpi is not None:
        out["png_dpi"] = int(args.png_dpi)
    if args.bg_fuzz is not None:
        out["bg_fuzz"] = int(args.bg_fuzz)

    # flatten
    if args.flatten:
        out["flatten"] = True

    # alpha matte
    if args.alpha_matte is not None:
        out["alpha_matte"] = bool(int(args.alpha_matte))
    if args.alpha_matte_color is not None:
        out["alpha_matte_color"] = str(args.alpha_matte_color)

    # pdf background
    if args.pdf_background is not None:
        out["pdf_background"] = str(args.pdf_background)

    # toggles (0/1 ou flag)
    if args.cutline is not None:
        out["cutline"] = bool(int(args.cutline))
    if args.border is not None:
        out["border"] = bool(int(args.border))
    if args.pdf is not None:
        out["pdf"] = bool(int(args.pdf))
    if args.eps is not None:
        out["eps"] = bool(int(args.eps))
    if args.zip is not None:
        out["zip"] = bool(int(args.zip))
    if args.debug is not None:
        out["debug"] = bool(int(args.debug))

    # aliases "no-*"
    if getattr(args, "no_border", False):
        out["border"] = False

    # cutline params
    if args.cutline_mm is not None:
        out["cutline_mm"] = float(args.cutline_mm)
    if args.cutline_margin_mm is not None:
        out["cutline_margin_mm"] = float(args.cutline_margin_mm)
    if args.cutline_color is not None:
        out["cutline_color"] = str(args.cutline_color)
    if args.cutline_layer_name is not None:
        out["cutline_layer_name"] = str(args.cutline_layer_name)
    if args.cutline_shape is not None:
        out["cutline_shape"] = str(args.cutline_shape)

    # border params
    if args.border_mm is not None:
        out["border_mm"] = float(args.border_mm)
    if args.border_color is not None:
        out["border_color"] = str(args.border_color)
    if args.border_layer_name is not None:
        out["border_layer_name"] = str(args.border_layer_name)

    return out


# ----------------------------
# Main
# ----------------------------
def main() -> None:
    ap = argparse.ArgumentParser(
        description="Gera SVG/PDF/EPS com PNG embutido (cores fiéis) + cutline/borda vetorial."
    )

    ap.add_argument("--in", dest="inp", required=True, help="Arquivo de entrada (jpg/png/webp).")
    ap.add_argument("--preset-file", default=None, help="Arquivo JSON de presets (default: presets.json ao lado do script).")
    ap.add_argument("--preset", default=None, help="Nome do preset a aplicar.")
    ap.add_argument("--list-presets", action="store_true", help="Lista presets do JSON e sai.")

    ap.add_argument("--mode", default=None, choices=["sticker", "banner"])
    ap.add_argument("--sizes", action="append", default=[], help="Repita: --sizes 7cmx7cm")
    ap.add_argument("--outdir", default=None, help="Diretório de saída (default: pasta com nome do arquivo de entrada).")

    ap.add_argument("--png-dpi", dest="png_dpi", type=int, default=None)
    ap.add_argument("--bg-fuzz", dest="bg_fuzz", type=int, default=None)
    ap.add_argument("--flatten", action="store_true", help="Achata alpha em fundo branco (remove transparência).")

    # anti-halo (alpha matte): aceita "--alpha-matte" (liga) ou "--alpha-matte 0/1"
    ap.add_argument("--alpha-matte", dest="alpha_matte",
                    nargs="?", const=1, default=None, type=int, choices=[0, 1],
                    help="0/1: limpa RGB dos pixels transparentes (mantém alpha). Se omitido valor, assume 1.")
    ap.add_argument("--alpha-matte-color", dest="alpha_matte_color", default=None,
                    help='Cor do matte (ex: "white" ou "#ffffff").')

    # pdf background: "--pdf-background" sozinho assume white
    ap.add_argument("--pdf-background", dest="pdf_background",
                    nargs="?", const="white", default=None, choices=["transparent", "white"],
                    help='Fundo no PDF exportado: transparent ou white. Se passado sem valor, assume "white".')

    # toggles do wizard: aceitam flag pura OU 0/1
    ap.add_argument("--cutline", nargs="?", const=1, default=None, type=int, choices=[0, 1])
    ap.add_argument("--border",  nargs="?", const=1, default=None, type=int, choices=[0, 1])
    ap.add_argument("--pdf",     nargs="?", const=1, default=None, type=int, choices=[0, 1])
    ap.add_argument("--eps",     nargs="?", const=1, default=None, type=int, choices=[0, 1])
    ap.add_argument("--zip",     nargs="?", const=1, default=None, type=int, choices=[0, 1])
    ap.add_argument("--debug",   nargs="?", const=1, default=None, type=int, choices=[0, 1])

    # alias solicitado pelo wizard
    ap.add_argument("--no-border", action="store_true",
                    help="Desativa a borda (equivalente a --border 0).")

    # cutline params
    ap.add_argument("--cutline-mm", dest="cutline_mm", type=float, default=None)
    ap.add_argument("--cutline-margin-mm", dest="cutline_margin_mm", type=float, default=None)
    ap.add_argument("--cutline-color", dest="cutline_color", default=None)
    ap.add_argument("--cutline-layer-name", dest="cutline_layer_name", default=None)
    ap.add_argument("--cutline-shape", dest="cutline_shape", default=None,
                    help="auto|auto_geom|circle|ellipse")

    # border params
    ap.add_argument("--border-mm", dest="border_mm", type=float, default=None)
    ap.add_argument("--border-color", dest="border_color", default=None)
    ap.add_argument("--border-layer-name", dest="border_layer_name", default=None)

    args = ap.parse_args()

    inp = Path(args.inp).expanduser().resolve()
    if not inp.exists():
        die(f"Entrada não encontrada: {inp}")

    script_dir = Path(__file__).resolve().parent
    preset_file = Path(args.preset_file).expanduser().resolve() if args.preset_file else (script_dir / "presets.json")
    preset_data = load_presets_json(preset_file)

    if args.list_presets:
        list_presets(preset_data)
        return

    if not args.preset:
        die("Você precisa passar --preset (ou use --list-presets).")

    presets = preset_data.get("presets", {})
    if args.preset not in presets:
        die(f"Preset '{args.preset}' não existe no JSON. Use --list-presets.")

    cfg = merge_config(DEFAULTS, presets[args.preset])
    cfg = apply_overrides(cfg, args)

    if not cfg.get("sizes"):
        die("Nenhum tamanho definido (sizes). Configure no preset ou passe --sizes.")

    # outdir default: pasta com nome do arquivo de entrada
    out_dir = Path(args.outdir).expanduser().resolve() if args.outdir else (inp.parent / inp.stem)
    ensure_dir(out_dir)

    all_outputs: List[Path] = []
    for s in cfg["sizes"]:
        all_outputs += process_one_size(inp, out_dir, s, cfg)

    manifest_path = out_dir / "manifesto.txt"
    write_text(manifest_path, build_manifest(cfg, inp, out_dir, all_outputs))
    all_outputs.append(manifest_path)

    if bool(cfg.get("zip", True)):
        ts = time.strftime("%Y%m%d_%H%M%S")
        zip_path = out_dir / f"{inp.stem}_{ts}.zip"
        make_zip(zip_path, all_outputs)
        print(f"ZIP: {zip_path}")

    print(f"OK. Saída em: {out_dir}")


if __name__ == "__main__":
    main()

