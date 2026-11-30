"""Кадры лица из face/ в массивы для прошивки: PNG лежат в репозитории, Chrome и node при сборке не нужны."""

import json
import os

Import("env")  # noqa: F821

project = env.subst("$PROJECT_DIR")  # noqa: F821
source = os.path.join(project, "face")
target = os.path.join(env.subst("$BUILD_DIR"), "face")  # noqa: F821
LAYERS = ("base", "blink", "mouth", "front")


def png_size(data):
    return int.from_bytes(data[16:20], "big"), int.from_bytes(data[20:24], "big")


def array(name, data):
    rows = [
        ", ".join(str(b) for b in data[i : i + 32]) for i in range(0, len(data), 32)
    ]
    return "const uint8_t %s[] = {\n%s};\n" % (name, ",\n".join(rows))


def generate():
    with open(os.path.join(source, "frames.json"), encoding="utf-8") as f:
        manifest = json.load(f)
    blobs, table = [], []

    def layer(name, file, x, y):
        with open(os.path.join(source, file), "rb") as f:
            data = f.read()
        w, h = png_size(data)
        blobs.append(array(name, data))
        return "{%s, sizeof(%s), %d, %d, %d, %d}" % (name, name, x, y, w, h)

    for pose, entry in manifest["poses"].items():
        cells = []
        for kind in LAYERS:
            part = entry.get(kind)
            if part is None:
                cells.append("{}")
            elif kind == "base":
                cells.append(layer("k_%s_base" % pose, part, 0, 0))
            else:
                cells.append(
                    layer("k_%s_%s" % (pose, kind), part["file"], part["x"], part["y"])
                )
        motion = entry.get("motion")
        if motion:
            steps = ", ".join("%d, %d" % (dx, dy) for dx, dy in motion["steps"])
            blobs.append("const int8_t k_%s_motion[] = {%s};\n" % (pose, steps))
            cells.append(
                "{k_%s_motion, %d, %d}" % (pose, len(motion["steps"]), motion["period"])
            )
        else:
            cells.append("{}")
        loops = entry.get("loops", [])
        for i, loop in enumerate(loops):
            frames = [
                layer("k_%s_loop%d_%d" % (pose, i, k), file, loop["x"], loop["y"])
                for k, file in enumerate(loop["frames"])
            ]
            blobs.append(
                "const Layer k_%s_loop%d[] = {%s};\n" % (pose, i, ", ".join(frames))
            )
        if loops:
            blobs.append(
                "const Loop k_%s_loops[] = {%s};\n"
                % (
                    pose,
                    ", ".join(
                        "{k_%s_loop%d, %d, %d}"
                        % (pose, i, len(loop["frames"]), loop["period"])
                        for i, loop in enumerate(loops)
                    ),
                )
            )
            cells.append("k_%s_loops, %d" % (pose, len(loops)))
        else:
            cells.append("nullptr, 0")
        table.append(
            "    {sima::Face::%s, %s}," % (pose[0].upper() + pose[1:], ", ".join(cells))
        )
    color = int(manifest["background"].lstrip("#"), 16)
    return "".join(blobs) + (
        "const Frames kFrames[] = {\n%s\n};\n"
        "const uint32_t kBackground = 0x%06X;\n"
        "const int kFrameWidth = %d;\nconst int kFrameHeight = %d;\nconst int kPad = %d;\n"
    ) % (
        "\n".join(table),
        color,
        manifest["width"],
        manifest["height"],
        manifest["pad"],
    )


os.makedirs(target, exist_ok=True)
out = os.path.join(target, "face_frames.inc")
text = generate()
if not os.path.exists(out) or open(out, encoding="utf-8").read() != text:
    with open(out, "w", encoding="utf-8") as f:
        f.write(text)
env.Append(CPPPATH=[target])  # noqa: F821
