#!/usr/bin/env python3
# -*- coding: utf-8 -*-
#
# vetorizar_wizard_hybrid.py
#
# Copyright (C) 2026  Gustavo de Tarso
#
# This program is free software: you can redistribute it and/or modify
# it under the terms of the GNU General Public License as published by
# the Free Software Foundation, either version 3 of the License, or
# (at your option) any later version.
#
# This program is distributed in the hope that it will be useful,
# but WITHOUT ANY WARRANTY; without even the implied warranty of
# MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the
# GNU General Public License for more details.
#
# You should have received a copy of the GNU General Public License
# along with this program.  If not, see <https://www.gnu.org/licenses/>.
#
# Author: Gustavo de Tarso
# License: GPL-3.0-or-later
#
# ------------------------------------------------------------
# Wizard TUI (curses) para o core "vetorizar_hibrido_pad_cutline.py"
#
# Ajustes implementados:
#  1) 100% sinérgico: sempre passa --preset-file e usa paths absolutos
#  2) Preset = defaults; CLI = override final (wizard monta overrides)
#  3) Editor de sizes (usar do preset OU digitar novos)
#  4) Checklist de overrides (cutline/border/pdf/eps/zip/debug/flatten + overrides DPI/FUZZ)
#  5) Alerta de resolução (preventivo): avisa se a imagem é pequena p/ tamanho+DPI
#  6) (NOVO) Só pergunta DPI/FUZZ se você marcar "Override DPI" e/ou "Override BG fuzz"
# ------------------------------------------------------------

import curses
import json
import os
import re
import shlex
import subprocess
import sys
from pathlib import Path
from typing import Dict, List, Tuple, Optional

# -------- Config (com overrides por env) --------
SCRIPT_DIR = Path(__file__).resolve().parent

PY_BIN = os.environ.get("PY_BIN", "python3")
CORE_SCRIPT = Path(os.environ.get("PY_SCRIPT", str(SCRIPT_DIR / "vetorizar_hibrido_pad_cutline.py"))).expanduser().resolve()
PRESETS_FILE = Path(os.environ.get("PRESETS_FILE", str(SCRIPT_DIR / "presets.json"))).expanduser().resolve()

IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".tif", ".tiff", ".webp", ".bmp"}
SIZE_RE = re.compile(r"^\s*([0-9]+(?:\.[0-9]+)?)\s*(mm|cm|m|in)\s*x\s*([0-9]+(?:\.[0-9]+)?)\s*(mm|cm|m|in)\s*$", re.I)
VALID_UNITS = {"mm", "cm", "m", "in"}

HELP_TEXT = [
    "Controles:",
    "  ↑/↓ mover | ENTER confirmar | q/ESC sair",
    "  (File picker) BACKSPACE voltar | / filtrar | h ocultos",
    "",
]


# --------------------------------------------------
# Utils
# --------------------------------------------------
def die(msg: str, code: int = 1) -> None:
    print(f"ERRO: {msg}", file=sys.stderr)
    sys.exit(code)


def shell_join(cmd: List[str]) -> str:
    return " ".join(shlex.quote(c) for c in cmd)


def load_presets_json(path: Path) -> Dict[str, dict]:
    if not path.exists():
        raise RuntimeError(f"Arquivo de presets não encontrado: {path}")
    data = json.loads(path.read_text(encoding="utf-8"))
    presets = data.get("presets", {})
    if not isinstance(presets, dict) or not presets:
        raise RuntimeError("presets.json inválido: campo 'presets' ausente ou vazio.")
    return presets


def have_bin(name: str) -> bool:
    from shutil import which
    return which(name) is not None


def get_image_px(path: Path) -> Tuple[int, int]:
    """
    Tenta PIL; se não existir, tenta identify do ImageMagick.
    """
    try:
        from PIL import Image  # type: ignore
        with Image.open(path) as im:
            return int(im.size[0]), int(im.size[1])
    except Exception:
        pass

    if have_bin("identify"):
        cp = subprocess.run(
            ["identify", "-format", "%w %h", str(path)],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            check=False,
        )
        out = (cp.stdout or "").strip()
        try:
            w_s, h_s = out.split()
            return int(w_s), int(h_s)
        except Exception:
            raise RuntimeError(f"Não consegui ler dimensões (identify): '{out}'")
    raise RuntimeError("Não consegui ler dimensões da imagem. Instale pillow (python3-pil) ou ImageMagick (identify).")


def parse_size(size_str: str) -> Tuple[float, float, str]:
    m = SIZE_RE.match(size_str)
    if not m:
        raise ValueError(f"Tamanho inválido: '{size_str}' (ex: 7cmx7cm, 70mmx70mm, 1inx1in)")
    w = float(m.group(1))
    u1 = m.group(2).lower()
    h = float(m.group(3))
    u2 = m.group(4).lower()
    if u1 != u2:
        raise ValueError(f"Unidades diferentes não suportadas em '{size_str}'. Use a mesma unidade.")
    if u1 not in VALID_UNITS:
        raise ValueError(f"Unidade inválida em '{size_str}'. Use mm|cm|m|in.")
    return w, h, u1


def size_to_mm(w: float, h: float, unit: str) -> Tuple[float, float]:
    if unit == "mm":
        return w, h
    if unit == "cm":
        return w * 10.0, h * 10.0
    if unit == "m":
        return w * 1000.0, h * 1000.0
    if unit == "in":
        return w * 25.4, h * 25.4
    raise ValueError(f"Unidade desconhecida: {unit}")


def mm_to_px(mm: float, dpi: int) -> int:
    return int(round((mm / 25.4) * dpi))


def split_sizes(raw: str) -> List[str]:
    parts = []
    for chunk in re.split(r"[,\n;]+", raw):
        s = chunk.strip()
        if s:
            parts.append(s)
    return parts


# --------------------------------------------------
# Curses helpers
# --------------------------------------------------
def menu_select_one(stdscr, title: str, options: List[str], descriptions: List[str]) -> int:
    curses.curs_set(0)
    idx = 0

    while True:
        stdscr.clear()
        stdscr.addstr(0, 0, title, curses.A_BOLD)

        y = 2
        for line in HELP_TEXT:
            stdscr.addstr(y, 0, line)
            y += 1

        y0 = y
        height, _ = stdscr.getmaxyx()
        max_rows = max(6, height - y0 - 6)

        start = 0
        if idx >= max_rows:
            start = idx - max_rows + 1
        view = options[start:start + max_rows]

        for i, opt in enumerate(view):
            real_i = start + i
            attr = curses.A_REVERSE if real_i == idx else curses.A_NORMAL
            stdscr.addstr(y0 + i, 0, f"  {opt}", attr)

        desc = descriptions[idx] if 0 <= idx < len(descriptions) else ""
        stdscr.addstr(y0 + max_rows + 1, 0, f"Descrição: {desc}", curses.A_DIM)
        stdscr.addstr(y0 + max_rows + 3, 0, "↑↓ navegar | ENTER selecionar | q sair", curses.A_DIM)
        stdscr.refresh()

        ch = stdscr.getch()
        if ch in (curses.KEY_UP, ord("k")):
            idx = (idx - 1) % len(options)
        elif ch in (curses.KEY_DOWN, ord("j")):
            idx = (idx + 1) % len(options)
        elif ch in (ord("\n"), ord("\r"), curses.KEY_ENTER):
            return idx
        elif ch in (ord("q"), 27):
            raise KeyboardInterrupt


def prompt_text(stdscr, title: str, prompt: str, default: str = "") -> str:
    curses.curs_set(1)
    buf = list(default)

    while True:
        stdscr.clear()
        stdscr.addstr(0, 0, title, curses.A_BOLD)
        stdscr.addstr(2, 0, prompt)
        stdscr.addstr(4, 0, "".join(buf))
        stdscr.addstr(6, 0, "ENTER=ok | ESC=cancelar", curses.A_DIM)
        stdscr.move(4, len(buf))
        stdscr.refresh()

        ch = stdscr.getch()
        if ch in (ord("\n"), ord("\r"), curses.KEY_ENTER):
            return "".join(buf).strip()
        if ch in (27,):
            raise KeyboardInterrupt
        if ch in (curses.KEY_BACKSPACE, 127, 8):
            if buf:
                buf.pop()
        elif 32 <= ch <= 126:
            buf.append(chr(ch))


def confirm(stdscr, title: str, message: str) -> bool:
    curses.curs_set(0)
    while True:
        stdscr.clear()
        stdscr.addstr(0, 0, title, curses.A_BOLD)
        stdscr.addstr(2, 0, message)
        stdscr.addstr(4, 0, "s = sim | n = não", curses.A_DIM)
        stdscr.refresh()
        ch = stdscr.getch()
        if ch in (ord("s"), ord("S"), ord("y"), ord("Y")):
            return True
        if ch in (ord("n"), ord("N")):
            return False
        if ch in (ord("q"), 27):
            raise KeyboardInterrupt


def checklist(stdscr, title: str, items: List[Tuple[str, str, bool]], footer: str) -> Dict[str, bool]:
    curses.curs_set(0)
    idx = 0
    checked = {k: v for k, _, v in items}

    while True:
        stdscr.clear()
        stdscr.addstr(0, 0, title, curses.A_BOLD)

        y = 2
        for line in HELP_TEXT:
            stdscr.addstr(y, 0, line)
            y += 1
        y0 = y

        for i, (k, label, _) in enumerate(items):
            mark = "X" if checked.get(k, False) else " "
            line = f"[{mark}] {label}"
            attr = curses.A_REVERSE if i == idx else curses.A_NORMAL
            stdscr.addstr(y0 + i, 0, line, attr)

        stdscr.addstr(y0 + len(items) + 2, 0, footer, curses.A_DIM)
        stdscr.refresh()

        ch = stdscr.getch()
        if ch in (curses.KEY_UP, ord("k")):
            idx = (idx - 1) % len(items)
        elif ch in (curses.KEY_DOWN, ord("j")):
            idx = (idx + 1) % len(items)
        elif ch in (ord(" "),):
            k = items[idx][0]
            checked[k] = not checked.get(k, False)
        elif ch in (ord("\n"), ord("\r"), curses.KEY_ENTER):
            return checked
        elif ch in (ord("q"), 27):
            raise KeyboardInterrupt


def list_dir_entries(folder: Path, show_hidden: bool, filter_text: str) -> List[Tuple[str, Path, bool]]:
    out: List[Tuple[str, Path, bool]] = []
    try:
        for p in folder.iterdir():
            name = p.name
            if not show_hidden and name.startswith("."):
                continue
            if filter_text and filter_text.lower() not in name.lower():
                continue

            if p.is_dir():
                out.append((f"{name}/", p, True))
            elif p.suffix.lower() in IMAGE_EXTS:
                out.append((name, p, False))
    except PermissionError:
        return []

    out.sort(key=lambda t: (not t[2], t[0].lower()))
    return out


def file_picker(stdscr, start_dir: Path) -> Path:
    curses.curs_set(0)
    cur_dir = start_dir.expanduser().resolve()
    idx = 0
    show_hidden = False
    filter_text = ""

    while True:
        items = list_dir_entries(cur_dir, show_hidden, filter_text)

        stdscr.clear()
        stdscr.addstr(0, 0, "Selecione a imagem de entrada (navegue pelas pastas)", curses.A_BOLD)
        stdscr.addstr(1, 0, f"Pasta: {cur_dir}")
        stdscr.addstr(2, 0, f"Filtro: {filter_text or '(nenhum)'} | Ocultos: {'ON' if show_hidden else 'OFF'}", curses.A_DIM)
        stdscr.addstr(4, 0, "ENTER=abrir/selecionar | BACKSPACE=voltar | /=filtrar | h=ocultos | q=sair", curses.A_DIM)

        y0 = 6
        if not items:
            stdscr.addstr(y0, 0, "(sem itens correspondentes)", curses.A_DIM)
        else:
            idx = max(0, min(idx, len(items) - 1))
            height, _ = stdscr.getmaxyx()
            max_rows = max(6, height - y0 - 2)
            start = 0
            if idx >= max_rows:
                start = idx - max_rows + 1
            view = items[start:start + max_rows]

            for i, (disp, p, is_dir) in enumerate(view):
                real_i = start + i
                attr = curses.A_REVERSE if real_i == idx else curses.A_NORMAL
                stdscr.addstr(y0 + i, 0, f"  {disp}", attr)

        stdscr.refresh()
        ch = stdscr.getch()

        if ch in (curses.KEY_UP, ord("k")):
            if items:
                idx = (idx - 1) % len(items)
        elif ch in (curses.KEY_DOWN, ord("j")):
            if items:
                idx = (idx + 1) % len(items)
        elif ch in (ord("\n"), ord("\r"), curses.KEY_ENTER):
            if not items:
                continue
            _, p, is_dir = items[idx]
            if is_dir:
                cur_dir = p.resolve()
                idx = 0
            else:
                return p.resolve()
        elif ch in (curses.KEY_BACKSPACE, 127, 8):
            parent = cur_dir.parent
            if parent != cur_dir:
                cur_dir = parent
                idx = 0
        elif ch == ord("h"):
            show_hidden = not show_hidden
            idx = 0
        elif ch == ord("/"):
            try:
                filter_text = prompt_text(stdscr, "Filtro", "Digite parte do nome:", filter_text)
            except KeyboardInterrupt:
                pass
            idx = 0
        elif ch in (ord("q"), 27):
            raise KeyboardInterrupt


# --------------------------------------------------
# Resolution warning
# --------------------------------------------------
def build_resolution_warnings(img_px: Tuple[int, int], sizes: List[str], dpi: int, pad_mm: float) -> List[str]:
    wpx, hpx = img_px
    msgs: List[str] = []
    for s in sizes:
        try:
            w, h, unit = parse_size(s)
            w_mm, h_mm = size_to_mm(w, h, unit)
        except Exception as e:
            msgs.append(f"- {s}: inválido ({e})")
            continue

        total_w_mm = w_mm + 2.0 * pad_mm
        total_h_mm = h_mm + 2.0 * pad_mm

        need_w = mm_to_px(total_w_mm, dpi)
        need_h = mm_to_px(total_h_mm, dpi)

        ok = (wpx >= need_w) and (hpx >= need_h)
        if ok:
            msgs.append(f"- {s}: OK (img {wpx}x{hpx}px >= necessário ~{need_w}x{need_h}px @ {dpi}dpi)")
        else:
            msgs.append(f"- {s}: ATENÇÃO (img {wpx}x{hpx}px < necessário ~{need_w}x{need_h}px @ {dpi}dpi)")
    return msgs


def show_warnings(stdscr, title: str, lines: List[str]) -> None:
    curses.curs_set(0)
    idx = 0
    while True:
        stdscr.clear()
        stdscr.addstr(0, 0, title, curses.A_BOLD)

        y = 2
        stdscr.addstr(y, 0, "Checagem preventiva (não bloqueia). Se houver ATENÇÃO, considere:", curses.A_DIM)
        y += 1
        stdscr.addstr(y, 0, " - usar um MASTER maior, reduzir DPI ou reduzir tamanho físico.", curses.A_DIM)
        y += 2

        height, _ = stdscr.getmaxyx()
        max_rows = max(6, height - y - 4)
        start = 0
        if idx >= max_rows:
            start = idx - max_rows + 1
        view = lines[start:start + max_rows]

        for i, ln in enumerate(view):
            real_i = start + i
            attr = curses.A_REVERSE if real_i == idx else curses.A_NORMAL
            stdscr.addstr(y + i, 0, ln, attr)

        stdscr.addstr(y + max_rows + 2, 0, "ENTER=continuar | q=cancelar", curses.A_DIM)
        stdscr.refresh()

        ch = stdscr.getch()
        if ch in (curses.KEY_UP, ord("k")):
            idx = (idx - 1) % max(1, len(lines))
        elif ch in (curses.KEY_DOWN, ord("j")):
            idx = (idx + 1) % max(1, len(lines))
        elif ch in (ord("\n"), ord("\r"), curses.KEY_ENTER):
            return
        elif ch in (ord("q"), 27):
            raise KeyboardInterrupt


# --------------------------------------------------
# Build command (sinérgico com core)
# --------------------------------------------------
def build_cmd(
    preset_name: str,
    inp: Path,
    sizes: List[str],
    dpi: Optional[int],
    fuzz: Optional[int],
    flags: Dict[str, bool],
    cutline_shape: str,
    extra_args: str,
    override_dpi: bool,
    override_fuzz: bool,
) -> List[str]:
    cmd = [
        PY_BIN,
        str(CORE_SCRIPT),
        "--preset-file",
        str(PRESETS_FILE),
        "--preset",
        preset_name,
        "--in",
        str(inp),
    ]

    for s in sizes:
        cmd += ["--sizes", s]

    # Só passa se override marcado
    if override_dpi and dpi is not None:
        cmd += ["--png-dpi", str(dpi)]
    if override_fuzz and fuzz is not None:
        cmd += ["--bg-fuzz", str(fuzz)]

    if flags.get("flatten"):
        cmd += ["--flatten"]

    if flags.get("cutline"):
        cmd += ["--cutline", "--cutline-shape", cutline_shape]
    else:
        cmd += ["--no-cutline"]

    if flags.get("border"):
        cmd += ["--border"]
    else:
        cmd += ["--no-border"]

    if flags.get("pdf"):
        cmd += ["--pdf"]
    if flags.get("eps"):
        cmd += ["--eps"]

    if flags.get("zip"):
        cmd += ["--zip"]
    else:
        cmd += ["--no-zip"]

    if flags.get("debug"):
        cmd += ["--debug"]

    extra_args = (extra_args or "").strip()
    if extra_args:
        cmd += shlex.split(extra_args)

    return cmd


# --------------------------------------------------
# Wizard flow
# --------------------------------------------------
def wizard(stdscr):
    presets = load_presets_json(PRESETS_FILE)
    names = sorted(presets.keys())
    descs = [presets[n].get("description", "") if isinstance(presets[n], dict) else "" for n in names]

    # 1) preset
    pidx = menu_select_one(stdscr, "Escolha o preset (presets.json)", names, descs)
    preset_name = names[pidx]
    preset = presets[preset_name]

    # 2) file
    start_dir = Path.home() / "Imagens"
    if not start_dir.exists():
        start_dir = Path.cwd()
    inp = file_picker(stdscr, start_dir)

    # 3) sizes editor
    preset_sizes = preset.get("sizes", []) if isinstance(preset, dict) else []
    preset_sizes = preset_sizes if isinstance(preset_sizes, list) else []

    use_preset_sizes = True
    if preset_sizes:
        use_preset_sizes = confirm(
            stdscr,
            "Tamanhos (sizes)",
            f"Usar sizes do preset?\n\n{preset_sizes}\n"
        )
    else:
        use_preset_sizes = False

    if use_preset_sizes:
        sizes = [str(s) for s in preset_sizes]
    else:
        default = "7cmx7cm" if not preset_sizes else ", ".join(str(s) for s in preset_sizes)
        raw = prompt_text(
            stdscr,
            "Tamanhos (sizes)",
            "Digite sizes (ex: 7cmx7cm, 12cmx12cm). Separe por vírgula:",
            default=default,
        )
        sizes = split_sizes(raw)

    for s in sizes:
        parse_size(s)

    # 4) checklist de opções (inclui overrides dpi/fuzz)
    def _b(key: str, default: bool) -> bool:
        v = preset.get(key, default) if isinstance(preset, dict) else default
        return bool(v)

    preset_dpi = int(preset.get("png_dpi", 600)) if isinstance(preset, dict) else 600
    preset_fuzz = int(preset.get("bg_fuzz", 10)) if isinstance(preset, dict) else 10

    items = [
        ("cutline", "Cutline (magenta)", _b("cutline", True)),
        ("border", "Borda branca", _b("border", True)),
        ("pdf", "Exportar PDF", _b("pdf", True)),
        ("eps", "Exportar EPS", _b("eps", False)),
        ("zip", "Gerar ZIP automático", _b("zip", True)),
        ("debug", "Debug (preserva _work e logs)", _b("debug", False)),
        ("flatten", "Flatten (remove alpha contra branco)", _b("flatten", False)),
        ("override_dpi", f"Override DPI (default preset: {preset_dpi})", False),
        ("override_fuzz", f"Override BG fuzz (default preset: {preset_fuzz}%)", False),
    ]
    flags = checklist(stdscr, "Opções", items, footer="ESPAÇO=marca/desmarca | ENTER=ok | q sair")

    # 5) DPI/FUZZ só se marcado
    dpi: Optional[int] = None
    fuzz: Optional[int] = None

    if flags.get("override_dpi"):
        dpi_str = prompt_text(stdscr, "Raster", "PNG DPI (ex: 600):", default=str(preset_dpi))
        dpi = int(dpi_str)
    if flags.get("override_fuzz"):
        fuzz_str = prompt_text(stdscr, "Raster", "BG fuzz % (ex: 10):", default=str(preset_fuzz))
        fuzz = int(fuzz_str)

    # 6) cutline shape
    cutline_shape = str(preset.get("cutline_shape", "auto")) if isinstance(preset, dict) else "auto"
    if flags.get("cutline", False):
        shapes = ["auto", "auto_geom", "circle", "ellipse"]
        sidx = menu_select_one(
            stdscr,
            "Cutline shape",
            shapes,
            [
                "Auto: decide círculo vs elipse (tol do core)",
                "Auto_geom: decide pela geometria w/h (tol do core)",
                "Circle: círculo forçado",
                "Ellipse: elipse forçada",
            ],
        )
        cutline_shape = shapes[sidx]

    # 7) extras
    try:
        extra = prompt_text(
            stdscr,
            "Overrides extras (opcional)",
            "Cole flags extras (ex: --cutline-margin-mm 4 --border-mm 3) ou deixe vazio:",
            default="",
        )
    except KeyboardInterrupt:
        extra = ""

    # 8) aviso de resolução
    # dpi usado para checagem = override se marcado, senão preset
    dpi_for_check = dpi if (flags.get("override_dpi") and dpi is not None) else preset_dpi
    pad_mm = float(preset.get("cutline_margin_mm", 3.0)) if (isinstance(preset, dict) and flags.get("cutline", False)) else 0.0
    img_px = get_image_px(inp)
    warn_lines = build_resolution_warnings(img_px, sizes, dpi_for_check, pad_mm)
    show_warnings(stdscr, "Checagem de resolução", warn_lines)

    return preset_name, inp, sizes, dpi, fuzz, flags, cutline_shape, extra


# --------------------------------------------------
# Main
# --------------------------------------------------
def main():
    if not CORE_SCRIPT.exists():
        die(f"Core não encontrado: {CORE_SCRIPT}")
    if not PRESETS_FILE.exists():
        die(f"Presets não encontrado: {PRESETS_FILE}")

    try:
        preset_name, inp, sizes, dpi, fuzz, flags, cutline_shape, extra = curses.wrapper(wizard)
    except KeyboardInterrupt:
        print("\nCancelado.")
        sys.exit(0)
    except Exception as e:
        die(str(e))

    cmd = build_cmd(
        preset_name=preset_name,
        inp=inp,
        sizes=sizes,
        dpi=dpi,
        fuzz=fuzz,
        flags=flags,
        cutline_shape=cutline_shape,
        extra_args=extra,
        override_dpi=bool(flags.get("override_dpi")),
        override_fuzz=bool(flags.get("override_fuzz")),
    )

    print("\nComando gerado:\n")
    print(shell_join(cmd))

    print("\nExecutar agora? (s/N): ", end="")
    ans = (input().strip().lower() or "n")
    if ans in ("s", "sim", "y", "yes"):
        subprocess.run(cmd, check=False)
    else:
        print("\nOK — não executei. Copie e rode quando quiser.")


if __name__ == "__main__":
    main()

