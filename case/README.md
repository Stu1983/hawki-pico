# Case

A wall- or beam-mounted case for the Pico 2 W, with or without headers. ![preview](preview.png)

| File (`out/`) | What |
|---|---|
| `hawki_base.stl` | Base. Print open side up, no supports. |
| `hawki_lid_2colour.3mf` | Lid, already **face down**, with "Oil Monitor", the oil drop and "HAWKi" as a second object: give it the second filament (H2D: assign the other nozzle). The text is inlaid flush, 1.0 mm deep. |
| `hawki_lid.stl` + `hawki_lid_text.stl` | The same lid as two STLs, the right way up (flip them face down in the slicer). |

**Printed and fitted (17 Nov 2026):** `OilMonitorPico_final.3mf` is the Bambu Studio project that was actually printed: base and lid on one plate with the print settings saved (H2D, 0.16 mm). Open it to reprint as-is. It is the design before 6 Dec 2026: text 0.6 mm deep, and no key (its lid goes on either way round).

**Since 6 Dec 2026 (`out/`, not printed yet):** the text is 1.0 mm deep (half the lid, so the second colour is solid), and the lid only goes on one way round: a small lump on the base's rim at the end away from the USB fits a notch in the lid's skirt. Print base and lid from the same version.

**Settings:** PETG, 0.2 mm layers, 3 walls, 20% infill. Use the default inner-then-outer wall order. Outside: 57.5 × 26.2 × 18.5 mm, 48 mm wide across the screw ears, plus the 32 mm strain-relief tab at the USB end. Use about 4 mm countersunk wood screws.

**Fitting:**
- Drop the Pico onto the four pegs, USB end towards the opening. The pegs hold it 10 mm up, so soldered headers fit underneath.
- Plug the USB cable in, lay it in the groove on the saddle at the end of the tab, and pass a cable tie (up to 4.8 mm wide) through the slot under it. That takes the strain off the Pico's USB socket. The saddle sits just past a 20 mm plug moulding; change `PLUG_LEN` if yours is longer. ![strain relief](preview_strain_relief.png)
- Push the lid on, notch over the lump at the end away from the USB (the other way round it will not sit down). It snaps over the rim, so prise it off at the corners.

**Button and LED:**
- The U-shaped tongue under "Oil Monitor" is a flexible button over BOOTSEL. Hold it for 5 seconds to clear a forgotten PIN.
- The small hole next to it shows the LED.
- The button, LED and USB positions are the ones from the Pico mount that fitted your MiSTer flap exactly.
- The button flexes along the print layers, which is why it must be printed face down.

**Changing it:** sizes are at the top of `make_case.py` (`python3 case/make_case.py`; needs `trimesh manifold3d shapely matplotlib`), then `python3 case/check_case.py` checks the parts still fit (closed bodies, the lid seats one way only, solid lid under the text). For example:
- `BOOTSEL_X/Y`: where the button hole goes;
- `LIP_CLR`: a looser or tighter lid;
- `TEXT`, `SUB`: the words on the lid; `INLAY`: how deep they go;
- `KEY_Y`, `KEY_W`, `KEY_H`: the lid's key.
