# Companion artwork and font

`Marcellus-Regular.ttf` is the unmodified Marcellus typeface by Astigmatic, obtained
from the [Google Fonts repository](https://github.com/google/fonts/tree/main/ofl/marcellus).
Its SIL Open Font License and original copyright notice are in `Marcellus-OFL.txt`.
The Windows companion loads it privately for its own process; it does not install
a system font. Other platforms use Marcellus if available, otherwise Georgia.
This is a visual approximation of the requested fantasy interface typography.

`dark-leather.png` is an original material generated with the built-in image tool
on 2026-10-10. No screenshot or game asset was supplied to that generation. Classic
draws it behind window titles. The gold trim, corner plates and red lacquer button
faces are drawn in code by `wow_helper/theme.py` and `wow_helper/window_frame.py`;
no image file is used for them.

Generation prompt:

> Use case: stylized-concept. Asset type: a seamless tiling material texture for the narrow title bar of a desktop fantasy RPG companion. Generate one square 1024 by 1024 texture, filling the whole image edge to edge. Original hand-painted aged dark brown leather, nearly black espresso around #221a12, with restrained fine pores, subtle irregular scuffs, and very faint warm brown mottling. The texture must remain quiet and low contrast so small bright gold title text will be readable on top. Even flat illumination. Seamlessly tileable horizontally and vertically. No borders, frames, buttons, icons, text, symbols, stitching, holes, folds, objects, gradients, vignette, perspective, highlights, or copied game artwork. This is only the raw leather surface, an original material asset, not a UI mockup.

The returned texture is 1254 × 1254. Tk downsamples it when loading the theme; the
bundled PNG remains the original generated output. Hover, keyboard focus, pressed,
and disabled button states keep distinct edging and brightness.
