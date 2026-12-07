#!/usr/bin/env python3
"""Собирает один PDF фотокниги NetPrint «Стандарт», твёрдая обложка, 18×13 см.

Первая страница PDF — обложка 417×170 мм (4925×2008 px, корешок 7 мм
для блока 24–50 страниц). Дальше идут страницы блока по порядку,
183×133 мм (2161×1571 px). Форзацы не добавляются: первая страница
книги окажется справа, последняя слева.

Каждая иллюстрация переносится целиком, методом Lanczos, без обрезки
рамки, полей из чужих пикселей и дорисовки. Зона загиба обложки
заливается средним цветом прилегающего края — это поле шаблона NetPrint,
которое должно быть фоном.
"""

from __future__ import annotations

import argparse
import sys
from io import BytesIO
from pathlib import Path

import pikepdf
from PIL import Image, ImageStat

from prepare_netprint import JPEG_QUALITY, JPEG_SUBSAMPLING, SRGB_PROFILE_BYTES

PAGE_PX = (2161, 1571)
PAGE_MM = (183.0, 133.0)
COVER_PX = (4925, 2008)
COVER_MM = (417.0, 170.0)
# Границы белых сторонок на официальном шаблоне обложки 18×13, 24–50 стр.
BACK_BOX = (269, 230, 2312, 1790)  # x0, y0, x1, y1
FRONT_BOX = (2612, 230, 4655, 1790)
SPINE_BOX = (2312, 230, 2612, 1790)


def mm_to_pt(mm: float) -> float:
    return mm / 25.4 * 72.0


def _edge_color(image: Image.Image, side: str) -> tuple[int, int, int]:
    width, height = image.size
    if side == "left":
        strip = image.crop((0, 0, 4, height))
    elif side == "right":
        strip = image.crop((width - 4, 0, width, height))
    elif side == "top":
        strip = image.crop((0, 0, width, 4))
    else:
        strip = image.crop((0, height - 4, width, height))
    stat = ImageStat.Stat(strip)
    return tuple(int(round(value)) for value in stat.mean[:3])


def _fill_rect(image: Image.Image, box: tuple[int, int, int, int], color: tuple[int, int, int]) -> None:
    crop = image.crop(box)
    filled = Image.new("RGB", crop.size, color)
    image.paste(filled, box[:2])


def place_full_frame(canvas: Image.Image, source: Image.Image, box: tuple[int, int, int, int]) -> None:
    """Кладёт всю иллюстрацию в прямоугольник, не обрезая её."""
    x0, y0, x1, y1 = box
    fitted = source.convert("RGB").resize((x1 - x0, y1 - y0), Image.Resampling.LANCZOS)
    canvas.paste(fitted, (x0, y0))


def build_cover(front: Image.Image, back: Image.Image) -> Image.Image:
    """Обложка: оборот слева, лицо справа, корешок и расстав между ними.

    Иллюстрации кладутся на сторонки целиком. Зона загиба и корешок
    заливаются цветом прилегающего края: так фон доходит до реза,
    а картинка не зеркалится и не дублируется.
    """
    cover = Image.new("RGB", COVER_PX, (255, 255, 255))
    place_full_frame(cover, back, BACK_BOX)
    place_full_frame(cover, front, FRONT_BOX)
    back_board = cover.crop(BACK_BOX)
    front_board = cover.crop(FRONT_BOX)
    spine_color = tuple(
        (a + b) // 2
        for a, b in zip(_edge_color(back_board, "right"), _edge_color(front_board, "left"))
    )
    _fill_rect(cover, (0, 0, BACK_BOX[0], COVER_PX[1]), _edge_color(back_board, "left"))
    _fill_rect(cover, (FRONT_BOX[2], 0, COVER_PX[0], COVER_PX[1]), _edge_color(front_board, "right"))
    _fill_rect(cover, (BACK_BOX[0], 0, BACK_BOX[2], BACK_BOX[1]), _edge_color(back_board, "top"))
    _fill_rect(cover, (FRONT_BOX[0], 0, FRONT_BOX[2], FRONT_BOX[1]), _edge_color(front_board, "top"))
    _fill_rect(cover, (BACK_BOX[0], BACK_BOX[3], BACK_BOX[2], COVER_PX[1]), _edge_color(back_board, "bottom"))
    _fill_rect(cover, (FRONT_BOX[0], FRONT_BOX[3], FRONT_BOX[2], COVER_PX[1]), _edge_color(front_board, "bottom"))
    _fill_rect(cover, (SPINE_BOX[0], 0, SPINE_BOX[2], COVER_PX[1]), spine_color)
    return cover


def _jpeg_bytes(image: Image.Image) -> bytes:
    if image.mode != "RGB":
        image = image.convert("RGB")
    buffer = BytesIO()
    image.save(
        buffer,
        format="JPEG",
        quality=JPEG_QUALITY,
        subsampling=JPEG_SUBSAMPLING,
        dpi=(300, 300),
        icc_profile=SRGB_PROFILE_BYTES,
    )
    return buffer.getvalue()


def _add_image_page(pdf: pikepdf.Pdf, image: Image.Image, size_mm: tuple[float, float]) -> None:
    width_px, height_px = image.size
    width_pt = mm_to_pt(size_mm[0])
    height_pt = mm_to_pt(size_mm[1])
    stream = pikepdf.Stream(pdf, _jpeg_bytes(image))
    stream.Type = pikepdf.Name.XObject
    stream.Subtype = pikepdf.Name.Image
    stream.Width = width_px
    stream.Height = height_px
    stream.ColorSpace = pikepdf.Name.DeviceRGB
    stream.BitsPerComponent = 8
    stream.Filter = pikepdf.Name.DCTDecode
    stream.Interpolate = False
    page = pdf.add_blank_page(page_size=(width_pt, height_pt))
    page.Resources = pikepdf.Dictionary(XObject=pikepdf.Dictionary(Im0=stream))
    content = f"q {width_pt:.5f} 0 0 {height_pt:.5f} 0 0 cm /Im0 Do Q".encode("ascii")
    page.Contents = pikepdf.Stream(pdf, content)


def _page_image(path: Path) -> Image.Image:
    with Image.open(path) as source:
        source.load()
        image = source.convert("RGB")
        if image.size == PAGE_PX:
            return image.copy()
        return image.resize(PAGE_PX, Image.Resampling.LANCZOS)


def build_book_pdf(page_paths: list[Path], destination: Path) -> None:
    if len(page_paths) < 24 or len(page_paths) % 2:
        raise ValueError("в блоке нужно чётное число страниц от 24 до 160")
    if len(page_paths) > 160:
        raise ValueError("NetPrint принимает не больше 160 страниц блока")
    destination.parent.mkdir(parents=True, exist_ok=True)
    pdf = pikepdf.Pdf.new()
    with pdf.open_metadata() as meta:
        meta["dc:title"] = "Фотокнига Стандарт 18×13, твёрдая обложка"
        meta["dc:description"] = "Макет NetPrint: обложка 417×170 мм и страницы 183×133 мм, 300 dpi, RGB"
    front = Image.open(page_paths[0]).convert("RGB")
    back = Image.open(page_paths[-1]).convert("RGB")
    _add_image_page(pdf, build_cover(front, back), COVER_MM)
    front.close()
    back.close()
    for path in page_paths:
        _add_image_page(pdf, _page_image(path), PAGE_MM)
    pdf.save(destination, min_version="1.4", linearize=False)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Собрать PDF фотокниги NetPrint 18×13.")
    parser.add_argument("--input", default="NetPrint_ready", help="папка с page-01.jpg …")
    parser.add_argument("--output", default="NetPrint_ready/Bogdan_18x13_NetPrint.pdf")
    args = parser.parse_args(argv)
    folder = Path(args.input)
    pages = sorted(folder.glob("page-*.jpg"))
    if not pages:
        print(f"в {folder} нет файлов page-*.jpg", file=sys.stderr)
        return 1
    destination = Path(args.output)
    build_book_pdf(pages, destination)
    print(f"PDF: {destination}")
    print(f"страниц PDF: {1 + len(pages)} (обложка + {len(pages)} страниц блока)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
