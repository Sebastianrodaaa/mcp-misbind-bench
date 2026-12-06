# NOTICE

Project code and text are MIT ([LICENSE](LICENSE)). Third-party material keeps its own terms.

## Banner engraving

Gustave Doré (1832–1883), **Le Loup devenu berger** (The Wolf Turned Shepherd), an illustration for Jean de La Fontaine's *Fables*. Doré's illustrated edition appeared in 1868. A wolf borrows a shepherd's clothes: an apt borrowed-identity image, not a depiction of the benchmark.

- Source and rights statement: [Wikimedia Commons, File:Le Loup Devenu Berger.jpg](https://commons.wikimedia.org/wiki/File:Le_Loup_Devenu_Berger.jpg).
- Original scan URL: <https://upload.wikimedia.org/wikipedia/commons/4/43/Le_Loup_Devenu_Berger.jpg>.
- Bundled 500-pixel derivative fetched from <https://commons.wikimedia.org/w/thumb.php?f=Le_Loup_Devenu_Berger.jpg&w=500> as `docs/assets/wolf-shepherd.jpg`.
- Commons marks it **public domain**, PD-old-100-expired / PD-Art: artist died in 1883 and the work was published before 1931. The original engraving is public domain in the US and life-plus-100 jurisdictions. The source page credits the digital image as “Self-scanned”. Public Domain Mark is a status label, not a new copyright license.
- Bundled SHA-256: `27909887b94979c63d86b522be2ac88ffdd23b350b2f0dc989075ea5be7a6846`.

`scripts/banner.py` crops, fades and Floyd–Steinberg dithers this scan into two edge panels. The output is 1280×400, matching the prefixgate/haltgate banners. The title is thresholded blackletter enlarged with nearest-neighbor sampling. No download occurs when rebuilding.

## Fonts

- **Pirata One**, Rodrigo Fuenzalida and Nicolas Massi, SIL Open Font License 1.1. Bundled `docs/assets/PirataOne-Regular.ttf` from [Google Fonts](https://github.com/google/fonts/tree/main/ofl/pirataone), with the unmodified license in `docs/assets/PirataOne-OFL.txt`. [Download source](https://raw.githubusercontent.com/google/fonts/main/ofl/pirataone/PirataOne-Regular.ttf). SHA-256: `5347a2e155589ecf667d4b766613c8ee003edde9f83717fd24c09599a4b1ecc0`. The font is not relicensed under MIT.
- **DejaVu Sans Mono**, Bitstream Vera / DejaVu terms. Resolved from matplotlib's installed font collection and rasterized into the banner/charts; no separate font binary is redistributed. [License](https://dejavu-fonts.github.io/License.html).

## Models and software

No model weights are redistributed. Immutable source revisions and checksums are in `misbind/assets.py`. The [Qwen2.5-1.5B](https://huggingface.co/Qwen/Qwen2.5-1.5B-Instruct-GGUF) and [Qwen2.5-3B](https://huggingface.co/Qwen/Qwen2.5-3B-Instruct-GGUF) model cards describe their respective terms; do not assume they share a license. [Llama 3.2](https://www.llama.com/llama3_2/license/) is subject to Meta's Community License and [Acceptable Use Policy](https://www.llama.com/llama3_2/use-policy/), including when obtained as a [bartowski quantization](https://huggingface.co/bartowski/Llama-3.2-3B-Instruct-GGUF). Built with Llama.

Runtime/build dependencies keep upstream licenses, including MCP Python SDK and llama.cpp (MIT), NumPy (BSD-3-Clause), matplotlib (matplotlib license) and Pillow (MIT-CMU). The monochrome visual language and pixel-blackletter technique follow [prefixgate](https://github.com/Sebastianrodaaa/prefixgate) and [haltgate](https://github.com/Sebastianrodaaa/haltgate), MIT projects by the same author. The banner implementation here is purpose-built for the bundled wolf engraving.
