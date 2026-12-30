# StackChan firmware

ESP32 CoreS3 firmware for the optional Serafima desk companion.

- `face/` contains pre-rendered face PNG frames and `frames.json` embedded into firmware by `tools/embed_face.py` during PlatformIO builds.
- The original SVG/Node frame generator was retired; keep `face/` committed as the source asset for firmware builds.
- Build and test with `make build` and `make test` (requires PlatformIO).
