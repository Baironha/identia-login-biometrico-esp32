"""Genera los íconos de cara (30x30) para la OLED del ESP32 como arreglos PROGMEM."""
from PIL import Image, ImageDraw

S = 30


def front():
    im = Image.new("1", (S, S), 0); d = ImageDraw.Draw(im)
    d.ellipse([4, 1, 25, 28], outline=1, width=2)          # cabeza
    d.ellipse([9, 10, 12, 13], fill=1); d.ellipse([17, 10, 20, 13], fill=1)  # ojos
    d.line([15, 13, 15, 18], fill=1); d.line([15, 18, 13, 19], fill=1)       # nariz
    d.arc([10, 17, 20, 24], 20, 160, fill=1, width=1)       # boca
    return im


def profile_left():
    im = Image.new("1", (S, S), 0); d = ImageDraw.Draw(im)
    pts = [(18, 1), (11, 3), (8, 8), (7, 12), (3, 16), (7, 18), (7, 21), (9, 22), (8, 25), (12, 28),
           (20, 28), (22, 24), (26, 20), (27, 12), (25, 5), (18, 1)]
    d.line(pts, fill=1, width=2)                            # contorno mirando a la izquierda
    d.ellipse([10, 9, 12, 11], fill=1)                      # ojo
    d.arc([17, 11, 23, 19], 270, 90, fill=1, width=1)       # oreja
    return im


def to_c(name, im):
    rows = []
    for y in range(S):
        bits = [im.getpixel((x, y)) for x in range(32)] if False else [im.getpixel((x, y)) if x < S else 0 for x in range(32)]
        for b in range(4):
            byte = 0
            for i in range(8):
                byte = (byte << 1) | (1 if bits[b * 8 + i] else 0)
            rows.append(f"0x{byte:02X}")
    body = ",".join(rows)
    return f"static const uint8_t {name}[] PROGMEM = {{{body}}};"


if __name__ == "__main__":
    left = profile_left()
    right = left.transpose(Image.FLIP_LEFT_RIGHT)
    print("// Íconos 30x30 (ancho de fila 32 bits) generados por tools/make_icons.py")
    for n, im in [("ICON_FRONT", front()), ("ICON_LEFT", left), ("ICON_RIGHT", right)]:
        print(to_c(n, im))
        im.convert("L").resize((S * 8, S * 8), Image.NEAREST).save(f"{n}.png")
