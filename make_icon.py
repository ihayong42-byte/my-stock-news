# -*- coding: utf-8 -*-
"""홈 화면 아이콘 그림 만들기 (한 번만 실행하면 됩니다)

파란 바탕 위에 흰 신문 카드, 카드 안에 올라가는 주가 선과 기사 줄.
크게 그린 뒤 줄여서 테두리를 매끄럽게 만듭니다.
결과: icons/apple-touch-icon.png (180), icons/icon-192.png, icons/icon-512.png
"""

from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter

S = 1024
OUT = Path(__file__).resolve().parent / "icons"


def lerp(a, b, t):
    return tuple(round(a[i] + (b[i] - a[i]) * t) for i in range(3))


def draw_icon():
    # 1) 파란 바탕 (위는 밝고 아래는 진하게)
    top, bottom = (41, 151, 255), (0, 98, 210)
    bg = Image.new("RGB", (S, S))
    px = ImageDraw.Draw(bg)
    for y in range(S):
        px.line([(0, y), (S, y)], fill=lerp(top, bottom, y / (S - 1)))

    # 2) 카드 그림자
    card = (232, 206, 792, 818)
    shadow = Image.new("L", (S, S), 0)
    ImageDraw.Draw(shadow).rounded_rectangle((card[0], card[1] + 26, card[2], card[3] + 26), 84, fill=90)
    shadow = shadow.filter(ImageFilter.GaussianBlur(28))
    bg.paste((0, 40, 110), (0, 0), shadow)

    # 3) 흰 카드
    d = ImageDraw.Draw(bg)
    d.rounded_rectangle(card, 84, fill=(255, 255, 255))

    # 4) 올라가는 주가 선 (끝이 둥글게)
    blue = (0, 113, 227)
    pts = [(312, 492), (424, 404), (514, 446), (676, 296)]
    w = 46
    d.line(pts, fill=blue, width=w, joint="curve")
    for x, y in pts[:-1]:
        d.ellipse((x - w / 2, y - w / 2, x + w / 2, y + w / 2), fill=blue)
    x, y = pts[-1]
    d.ellipse((x - 40, y - 40, x + 40, y + 40), fill=blue)

    # 5) 기사 줄 (첫 줄은 진하게, 나머지는 연하게)
    d.rounded_rectangle((312, 586, 712, 630), 22, fill=(29, 29, 31))
    d.rounded_rectangle((312, 664, 712, 700), 18, fill=(210, 210, 215))
    d.rounded_rectangle((312, 734, 600, 770), 18, fill=(210, 210, 215))
    return bg


def main():
    OUT.mkdir(exist_ok=True)
    big = draw_icon()
    for name, size in (("apple-touch-icon.png", 180), ("icon-192.png", 192), ("icon-512.png", 512)):
        big.resize((size, size), Image.LANCZOS).save(OUT / name, optimize=True)
    big.resize((512, 512), Image.LANCZOS).save(OUT / "preview-512.png")
    print("아이콘 저장:", OUT)


if __name__ == "__main__":
    main()
