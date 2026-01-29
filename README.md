# Print Prep Toolkit (vetorização híbrida + cutline)

Pipeline em **Python** para preparar artes para gráfica com **dimensão física exata** (ex.: 7×7 cm), mantendo **cores fiéis** via **PNG embutido** no SVG e adicionando **cutline** (recorte) e **borda** (opcional) como **vetor** em camadas separadas.

> Ideal para **stickers**, mas também suporta presets para **camiseta** e **bandeira** (sem cutline/borda).

---

## O que este projeto faz

A partir de uma imagem (PNG/JPG/WebP):

1. Remove fundo branco (com tolerância `fuzz`).
2. Gera um **PNG padded** com canvas exatamente no tamanho físico escolhido (ex.: 7×7 cm) e DPI configurável.
3. Opcional: aplica **anti-halo** para leitores PDF (ex.: Atril/Poppler) mantendo a transparência.
4. Cria um **SVG** com o **PNG embutido** (base64) + camadas vetoriais:
   - `CutContour` (cutline)
   - `BORDER_WHITE` (borda branca)
5. Exporta **PDF** (e opcionalmente **EPS**) via **Inkscape**.
6. Opcional: empacota tudo em um **.zip** com `manifesto.txt`.

---

## Requisitos

- **Python 3.10+**
- **ImageMagick** (`magick` ou `convert`)
- **Inkscape** (CLI)
- Linux recomendado (testado em Debian)

Instalação de dependências no Debian/Ubuntu:

```bash
sudo apt update
sudo apt install -y inkscape imagemagick
```

---

## Estrutura sugerida do repositório

```text
.
├── vetorizar_wizard_hybrid.py
├── vetorizar_hibrido_pad_cutline.py
├── presets.json
├── examples/
│   └── sarues_selvagens.png
└── README.md
```

---

## Uso rápido

### 1) Usar o wizard (interativo)

```bash
python3 vetorizar_wizard_hybrid.py
```

O wizard monta e executa o comando para o core.

### 2) Usar o core (direto)

Exemplo (sticker 7×7 cm, cutline ativa, sem borda, PDF + ZIP):

```bash
python3 vetorizar_hibrido_pad_cutline.py \
  --preset-file presets.json \
  --preset sticker_medio \
  --in sarues_selvagens.png \
  --sizes 7cmx7cm \
  --cutline \
  --cutline-shape auto \
  --no-border \
  --pdf \
  --zip
```

> Dica: o core aceita `--cutline`/`--border`/`--pdf`/`--zip` como **flags sem argumento** e também aceita `0/1` (ex.: `--border 0`).

---

## Presets (`presets.json`)

Você define presets em JSON, por exemplo:

- `sticker_pequeno` (5×5 cm)
- `sticker_medio` (7×7 cm)
- `sticker_grande` (12×12 cm)
- `camiseta` (30×30 cm)
- `bandeira` (150×150 cm)

Campos principais:

- `png_dpi` — DPI do PNG final
- `bg_fuzz` — tolerância para remover branco
- `cutline` — ativa/desativa cutline
- `cutline_shape` — `auto` / `auto_geom` / `circle` / `ellipse`
- `cutline_margin_mm` — margem interna (ajuda a “encaixar” a arte)
- `border` — ativa/desativa borda branca
- `border_mm` — espessura da borda (em mm)
- `pdf` / `eps` / `zip` — exports

Listar presets:

```bash
python3 vetorizar_hibrido_pad_cutline.py --preset-file presets.json --list-presets --in dummy.png
```

> O `--in` é exigido pelo argparse; use qualquer arquivo existente.

---

## Saídas geradas

Para um input `sarues_selvagens.png` com `--sizes 7cmx7cm`, você costuma obter:

- `sarues_selvagens_7cmx7cm_padded.png` (raster final)
- `sarues_selvagens_sticker_7cmx7cm.svg` (PNG embutido + layers)
- `sarues_selvagens_sticker_7cmx7cm.pdf` (export via Inkscape)
- `manifesto.txt`
- `sarues_selvagens_YYYYMMDD_HHMMSS.zip` (se `zip=true`)

---

## Flags importantes

### `--flatten`
Achata transparência em fundo branco (o PNG fica “quadrado branco”).

- Use **apenas** se você *quer* fundo branco.
- Para manter transparência, **não use** `--flatten`.

### `--alpha-matte` (anti-halo no Atril/Poppler)
Mantém o **alpha** (transparência), mas pinta o **RGB dos pixels transparentes** (por padrão branco), reduzindo “moldura”/halo em alguns viewers PDF.

```bash
--alpha-matte --alpha-matte-color white
```

### `--no-border`
Desativa a borda (equivalente a `--border 0`). Útil quando você quer apenas cutline.

---

## Solução de problemas

### “Vejo um fundo branco no PDF (Atril)”
- Se você usou `--flatten`, o fundo branco **é real** (o alpha foi removido).
- Se **não** usou `--flatten`, o PDF ainda pode aparecer com “papel branco” no viewer, mas a arte pode estar transparente. Verifique no Inkscape.

### “Aparece uma moldura tênue/quadrado em volta da imagem”
Isso costuma ser artefato de interpolação/anti-alias em viewers (Atril/Poppler).

- Use `--alpha-matte` (mantendo transparência) **ou**
- Use `--flatten` (se o fundo branco for aceitável).

### “Argument --cutline expected one argument”
Use a versão do core que aceita `--cutline` como flag (este repositório).  
Se estiver em core antigo, chame como `--cutline 1`.

### “Unrecognized arguments: --no-border”
O core precisa suportar `--no-border`. Este repositório já inclui.

---

## Roadmap (ideias)

- [ ] `--no-cutline`, `--no-pdf`, `--no-zip` (aliases)
- [ ] Saída em “layers” Inkscape (groupmode=layer + label)
- [ ] Testes automatizados de dimensão (render e comparação)
- [ ] CI no GitHub Actions (lint + smoke test)

---

## Licença

- Código: **GPL-3.0-or-later**
- Artes de exemplo: mantenha a licença correspondente (se aplicável)

---

## Contribuindo

PRs e issues são bem-vindos:

1. Fork
2. Crie branch (`feature/minha-melhoria`)
3. Commit
4. Pull Request

---

## Créditos

- ImageMagick (raster)
- Inkscape (export PDF/EPS)
