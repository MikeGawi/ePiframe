# Supported displays

<!-- Made by scripts/displays.py from src/epiframe/display/models.py: don't edit -->

Choose the display by its name in *Settings → Display → Choose the display* of the
WebUI: it sets the type, the driver, the colors and the size together. The *Test
pattern* there shows whether they are right. In `config.cfg` set the values of the
tables: `epaper_type` (the maker), `display` (the driver), `epaper_color`,
`image_width` and `image_height`.

* Any HDMI or Composite screen works too: `display_type=HDMI` and its size.
* A display that isn't here may still work with the settings written by hand.
* The displays come from the drivers of the vendor libraries. *Tested* are the ones
  the author checked on a real panel; if yours works, or doesn't, please
  [tell us](https://github.com/MikeGawi/ePiframe/discussions).
* The sizes are the ones of a horizontal frame; a vertical frame keeps them and sets
  `horizontal=0`.

## Waveshare

| Display | `display` | `epaper_color` | Size | 4 grays | Fast refresh | Partial refresh | Tested |
| --- | --- | --- | --- | --- | --- | --- | --- |
| 1.02" | `epd1in02` | BW | 128x80 |  |  | yes |  |
| 1.54" | `epd1in54` | BW | 200x200 |  |  |  |  |
| 1.54" V2 | `epd1in54_V2` | BW | 200x200 |  |  | yes |  |
| 1.54" (B) | `epd1in54b` | BW+Red | 200x200 |  |  |  |  |
| 1.54" (B) V2 | `epd1in54b_V2` | BW+Red | 200x200 |  |  |  |  |
| 1.54" (C) | `epd1in54c` | BW+Yellow | 152x152 |  |  |  |  |
| 1.64" (G) | `epd1in64g` | 4 colors | 168x168 |  |  |  |  |
| 2.13" | `epd2in13` | BW | 250x122 |  |  |  |  |
| 2.13" V2 | `epd2in13_V2` | BW | 250x122 |  |  | yes |  |
| 2.13" V3 | `epd2in13_V3` | BW | 250x122 |  |  | yes |  |
| 2.13" V4 | `epd2in13_V4` | BW | 250x122 |  | yes | yes |  |
| 2.13" (B) | `epd2in13bc` | BW+Red | 212x104 |  |  |  |  |
| 2.13" (B) V3 | `epd2in13b_V3` | BW+Red | 212x104 |  |  |  |  |
| 2.13" (B) V4 | `epd2in13b_V4` | BW+Red | 250x122 |  |  |  |  |
| 2.13" (C) | `epd2in13bc` | BW+Yellow | 212x104 |  |  |  |  |
| 2.13" (D) | `epd2in13d` | BW | 212x104 |  |  | yes |  |
| 2.13" (G) | `epd2in13g` | 4 colors | 250x122 |  |  |  |  |
| 2.15" (B) | `epd2in15b` | BW+Red | 296x160 |  |  |  |  |
| 2.15" (G) | `epd2in15g` | 4 colors | 296x160 |  |  |  |  |
| 2.36" (G) | `epd2in36g` | 4 colors | 296x168 |  |  |  |  |
| 2.66" | `epd2in66` | BW | 296x152 |  |  |  |  |
| 2.66" (B) | `epd2in66b` | BW+Red | 296x152 |  |  |  |  |
| 2.66" (G) | `epd2in66g` | 4 colors | 360x184 |  |  |  |  |
| 2.7" | `epd2in7` | BW | 264x176 | yes |  |  |  |
| 2.7" V2 | `epd2in7_V2` | BW | 264x176 | yes | yes | yes |  |
| 2.7" (B) | `epd2in7b` | BW+Red | 264x176 |  |  |  |  |
| 2.7" (B) V2 | `epd2in7b_V2` | BW+Red | 264x176 |  |  |  |  |
| 2.9" | `epd2in9` | BW | 296x128 |  |  |  |  |
| 2.9" V2 | `epd2in9_V2` | BW | 296x128 | yes | yes | yes |  |
| 2.9" V3 | `epd2in9_V3` | BW | 296x128 | yes | yes | yes |  |
| 2.9" (B) | `epd2in9bc` | BW+Red | 296x128 |  |  |  |  |
| 2.9" (B) V3 | `epd2in9b_V3` | BW+Red | 296x128 |  |  |  |  |
| 2.9" (B) V4 | `epd2in9b_V4` | BW+Red | 296x128 |  | yes | yes |  |
| 2.9" (C) | `epd2in9bc` | BW+Yellow | 296x128 |  |  |  |  |
| 2.9" (D) | `epd2in9d` | BW | 296x128 |  |  | yes |  |
| 3" (G) | `epd3in0g` | 4 colors | 400x168 |  |  |  |  |
| 3.52" | `epd3in52` | BW | 360x240 |  |  |  |  |
| 4.2" | `epd4in2` | BW | 400x300 | yes |  |  |  |
| 4.2" V2 | `epd4in2_V2` | BW | 400x300 | yes | yes | yes |  |
| 4.2" (B) | `epd4in2bc` | BW+Red | 400x300 |  |  |  |  |
| 4.2" (B) V2 | `epd4in2b_V2` | BW+Red | 400x300 |  |  |  |  |
| 4.2" (B) V2, older revision | `epd4in2b_V2_old` | BW+Red | 400x300 |  |  |  |  |
| 4.2" (C) | `epd4in2bc` | BW+Yellow | 400x300 |  |  |  |  |
| 4.26" | `epd4in26` | BW | 800x480 | yes | yes | yes |  |
| 4.37" (G) | `epd4in37g` | 4 colors | 512x368 |  |  |  |  |
| 5.65" (F) | `epd5in65f` | 7 colors | 600x448 |  |  |  |  |
| 5.79" | `epd5in79` | BW | 792x272 | yes | yes | yes |  |
| 5.79" (B) | `epd5in79b` | BW+Red | 792x272 |  |  |  |  |
| 5.79" (G) | `epd5in79g` | 4 colors | 792x272 |  |  |  |  |
| 5.83" | `epd5in83` | BW | 600x448 |  |  |  |  |
| 5.83" V2 | `epd5in83_V2` | BW | 648x480 | yes | yes | yes |  |
| 5.83" (B) | `epd5in83bc` | BW+Red | 600x448 |  |  |  |  |
| 5.83" (B) V2 | `epd5in83b_V2` | BW+Red | 648x480 |  |  |  |  |
| 5.83" (C) | `epd5in83bc` | BW+Yellow | 600x448 |  |  |  |  |
| 7.3" (E) | `epd7in3e` | 7 colors | 800x480 |  |  |  |  |
| 7.3" (F) | `epd7in3f` | 7 colors | 800x480 |  |  |  | yes |
| 7.3" (G) | `epd7in3g` | 4 colors | 800x480 |  |  |  |  |
| 7.5" | `epd7in5` | BW | 640x384 |  |  |  |  |
| 7.5" V2 | `epd7in5_V2` | BW | 800x480 | yes | yes | yes | yes |
| 7.5" V2, older revision | `epd7in5_V2_old` | BW | 800x480 |  | yes | yes |  |
| 7.5" HD | `epd7in5_HD` | BW | 880x528 |  |  |  |  |
| 7.5" (B) | `epd7in5bc` | BW+Red | 640x384 |  |  |  |  |
| 7.5" (B) V2 | `epd7in5b_V2` | BW+Red | 800x480 |  | yes |  |  |
| 7.5" (B) V2, older revision | `epd7in5b_V2_old` | BW+Red | 800x480 |  |  |  |  |
| 7.5" (B) HD | `epd7in5b_HD` | BW+Red | 880x528 |  |  |  |  |
| 7.5" (C) | `epd7in5bc` | BW+Yellow | 640x384 |  |  |  |  |
| 13.3" (B) | `epd13in3b` | BW+Red | 960x680 |  |  | yes |  |
| 13.3" (K) | `epd13in3k` | BW | 960x680 | yes |  | yes |  |

Not supported:

* `epd3in7`: its driver has no usual display method.
* `epd4in01f`: its driver doesn't reduce the colors of a photo.

## Pimoroni

| Display | `display` | `epaper_color` | Size | Tested |
| --- | --- | --- | --- | --- |
| Inky pHAT 2.13" | `phat` | BW | 212x104 |  |
| Inky pHAT 2.13" | `phat` | BW+Red | 212x104 |  |
| Inky pHAT 2.13" | `phat` | BW+Yellow | 212x104 |  |
| Inky pHAT 2.13" (SSD1608) | `inky_ssd1608` | BW | 250x122 |  |
| Inky pHAT 2.13" (SSD1608) | `inky_ssd1608` | BW+Red | 250x122 |  |
| Inky pHAT 2.13" (SSD1608) | `inky_ssd1608` | BW+Yellow | 250x122 |  |
| Inky pHAT 2.13" 4 colors | `inky_jd79661` | 4 colors | 250x122 |  |
| Inky Impression 4" 7 colors | `inky_uc8159` | 7 colors | 640x400 |  |
| Inky Impression 4" Spectra 6 | `inky_e640` | 7 colors | 600x400 |  |
| Inky wHAT 4.2" | `what` | BW | 400x300 |  |
| Inky wHAT 4.2" | `what` | BW+Red | 400x300 |  |
| Inky wHAT 4.2" | `what` | BW+Yellow | 400x300 |  |
| Inky wHAT 4.2" (SSD1683) | `inky_ssd1683` | BW | 400x300 |  |
| Inky wHAT 4.2" (SSD1683) | `inky_ssd1683` | BW+Red | 400x300 |  |
| Inky wHAT 4.2" (SSD1683) | `inky_ssd1683` | BW+Yellow | 400x300 |  |
| Inky wHAT 4.2" 4 colors (JD79668) | `inky_jd79668` | 4 colors | 400x300 |  |
| Inky wHAT 4.2" 4 colors (SSD2683) | `inky_ssd2683` | 4 colors | 400x300 |  |
| Inky Impression 5.7" 7 colors | `inky_uc8159` | 7 colors | 600x448 |  |
| Inky Impression 7.3" 7 colors | `inky_ac073tc1a` | 7 colors | 800x480 |  |
| Inky Impression 7.3" Spectra 6 | `inky_e673` | 7 colors | 800x480 |  |
| Inky Impression 13.3" Spectra 6 | `inky_el133uf1` | 7 colors | 1600x1200 |  |

The Spectra 6 panels have 6 colors: set `epaper_color` to `7 colors`.
