#!/usr/bin/env python3
"""Пакетная подготовка иллюстраций детской фотокниги к печати в NetPrint.

Берёт исходники из папки input (PNG, WEBP, JPG, JPEG), приводит к
2126×1535 px, JPEG, sRGB, quality=100, 4:4:4, 300 dpi и складывает
результат в NetPrint_ready. Оригиналы не изменяются.

Геометрия — только исходный кадр целиком, от первого до последнего
пикселя. Холст не расширяется, поля не добавляются, края не зеркалятся
и не дублируются, рамка не обрезается. Любые пропорции приводятся к
2126×1535 методом Lanczos. Уже лежащий в NetPrint_ready файл не
перезаписывается. Повторяющиеся полосы и фрагменты соседних страниц
автоматически не исправляются: такой файл пропускается.

Примеры:
    python prepare_netprint.py
    python prepare_netprint.py "C:\\Users\\tetra\\Downloads\\Bogdan_all_images"
    python prepare_netprint.py --input input --output NetPrint_ready --report report.txt
"""

from __future__ import annotations

import argparse
import sys
from dataclasses import dataclass, field
from datetime import datetime
from io import BytesIO
from pathlib import Path

from PIL import Image, ImageChops, ImageCms, ImageOps, ImageStat, UnidentifiedImageError

TARGET_W = 2126
TARGET_H = 1535
TARGET_RATIO = TARGET_W / TARGET_H
JPEG_QUALITY = 100
JPEG_SUBSAMPLING = 0
DPI = (300, 300)
SUPPORTED_EXTENSIONS = {".png", ".webp", ".jpg", ".jpeg"}

# Повторяющаяся полоса считается артефактом, только если она почти
# совпадает с соседней полосой и занимает не больше этой доли стороны.
REPEATED_BAND_MAX_FRACTION = 0.45
# Шов у края ищется не дальше этой доли ширины или высоты.
EDGE_SEAM_FRACTION = 0.12
# Среднее поканальное отличие JPEG quality=100 / 4:4:4 от кадра в памяти.
MAX_JPEG_MEAN_DIFF = 2.0

ANALYSIS_MAX_SIDE = 900


class ConversionError(Exception):
    """Файл нельзя безопасно отправить в печать автоматически."""


@dataclass
class ItemResult:
    source_name: str
    status: str  # success | manual | error
    lines: list[str] = field(default_factory=list)
    output_name: str | None = None


@dataclass
class BatchResult:
    items: list[ItemResult]
    ignored: list[str]

    @property
    def successes(self) -> list[ItemResult]:
        return [item for item in self.items if item.status == "success"]

    @property
    def manual(self) -> list[ItemResult]:
        return [item for item in self.items if item.status == "manual"]

    @property
    def errors(self) -> list[ItemResult]:
        return [item for item in self.items if item.status == "error"]


def _srgb_profile_bytes() -> bytes:
    profile = ImageCms.ImageCmsProfile(ImageCms.createProfile("sRGB"))
    return profile.tobytes()


SRGB_PROFILE_BYTES = _srgb_profile_bytes()


def _flat(image: Image.Image) -> list[int]:
    if hasattr(image, "get_flattened_data"):
        return list(image.get_flattened_data())
    return list(image.getdata())


def _mean_abs_diff(left: Image.Image, right: Image.Image) -> float:
    stat = ImageStat.Stat(ImageChops.difference(left, right))
    return sum(stat.mean) / len(stat.mean)


def _stddev(image: Image.Image) -> float:
    stat = ImageStat.Stat(image)
    return sum(stat.stddev) / len(stat.stddev)


def _analysis_image(image: Image.Image) -> tuple[Image.Image, float]:
    """Уменьшенная RGB-копия только для поиска артефактов, не для печати."""
    rgb = image.convert("RGB")
    scale = min(1.0, ANALYSIS_MAX_SIDE / max(rgb.size))
    if scale < 1.0:
        width = max(1, round(rgb.width * scale))
        height = max(1, round(rgb.height * scale))
        rgb = rgb.resize((width, height), Image.Resampling.BOX)
        scale = width / image.width
    return rgb, scale


def _similar_clone(reference: Image.Image, other: Image.Image) -> bool:
    """Почти точная копия содержательной полосы, а не плавный фон или угол с номером."""
    deviation = _stddev(reference)
    if deviation < 15.0:
        return False
    difference = _mean_abs_diff(reference, other)
    limit = min(10.0, max(3.0, deviation * 0.14))
    if difference > limit:
        return False
    return _broad_detail(reference)


def _crop_band(
    image: Image.Image,
    side: str,
    start: int,
    band: int,
) -> Image.Image:
    width, height = image.size
    if side == "left":
        return image.crop((start, 0, start + band, height))
    if side == "right":
        return image.crop((width - (start + band), 0, width - start, height))
    if side == "top":
        return image.crop((0, start, width, start + band))
    return image.crop((0, height - (start + band), width, height - start))


def detect_repeated_bands(image: Image.Image) -> list[str]:
    """Ищет уже вшитые в исходник повторяющиеся полосы у краёв.

    Автоматически они не вырезаются: такой файл уходит на ручную проверку.
    Сплошная рамка и узор на всю страницу не считаются краевым артефактом.
    """
    rgb, scale = _analysis_image(image)
    findings: list[str] = []
    sides = {
        "left": ("слева", rgb.width),
        "right": ("справа", rgb.width),
        "top": ("сверху", rgb.height),
        "bottom": ("снизу", rgb.height),
    }
    for side, (title, length) in sides.items():
        if length < 48:
            continue
        max_band = max(8, int(length * 0.12))
        found_band: int | None = None
        copies = 0
        for band in range(4, max_band + 1):
            if band * 2 >= length:
                break
            limit = int(length * REPEATED_BAND_MAX_FRACTION)
            pos = 0
            matched = 0
            while pos + band * 2 <= length and pos < limit:
                current = _crop_band(rgb, side, pos, band)
                nxt = _crop_band(rgb, side, pos + band, band)
                if not _similar_clone(current, nxt):
                    break
                matched += 1
                pos += band
            if matched < 1 or pos >= limit:
                continue
            if pos + band > length:
                continue
            following = _crop_band(rgb, side, pos + band, band)
            cloned = _crop_band(rgb, side, pos, band)
            gap = _mean_abs_diff(cloned, following)
            if gap < 18.0:
                continue
            found_band = band
            copies = matched + 1
            break
        if found_band is not None:
            original_px = max(1, round(found_band / scale))
            findings.append(
                "у края "
                f"{title} уже есть повторяющаяся полоса "
                f"(около {copies} одинаковых фрагментов, ширина около {original_px} px). "
                "Автоматически не исправлялось"
            )
    return findings


def _axis_energy(image: Image.Image, horizontal: bool) -> list[int]:
    gray = image.convert("L")
    width, height = gray.size
    if horizontal:
        grad = ImageChops.difference(
            gray.crop((0, 0, width - 1, height)),
            gray.crop((1, 0, width, height)),
        )
        reduced = grad.resize((width - 1, 1), Image.Resampling.BOX)
    else:
        grad = ImageChops.difference(
            gray.crop((0, 0, width, height - 1)),
            gray.crop((0, 1, width, height)),
        )
        reduced = grad.resize((1, height - 1), Image.Resampling.BOX)
    return [int(value) for value in _flat(reduced)]


def _edge_peaks(energies: list[int]) -> tuple[int | None, int | None]:
    count = len(energies)
    margin = max(8, int(count * EDGE_SEAM_FRACTION))
    center = energies[margin : count - margin] or [0]
    median = sorted(center)[len(center) // 2]
    threshold = max(35, median * 4 + 15)

    def strongest(indices: range) -> int | None:
        best_index: int | None = None
        best_value = threshold - 1
        for index in indices:
            value = energies[index]
            if value < threshold:
                continue
            previous = energies[index - 1] if index > 0 else 0
            nxt = energies[index + 1] if index + 1 < count else 0
            if value < previous or value < nxt:
                continue
            if value > best_value:
                best_value = value
                best_index = index
        return best_index

    left = strongest(range(2, margin))
    right = strongest(range(count - margin, max(count - margin, count - 2)))
    return left, right


def _outside_stroke(sliver: Image.Image, side: str) -> Image.Image:
    """Убирает саму линию рамки, чтобы не принять её за чужую страницу."""
    width, height = sliver.size
    pad = 5
    if side in ("слева", "справа"):
        if width <= pad + 8:
            return sliver.crop((0, 0, 0, 0))
        if side == "слева":
            return sliver.crop((0, 0, width - pad, height))
        return sliver.crop((pad, 0, width, height))
    if height <= pad + 8:
        return sliver.crop((0, 0, 0, 0))
    if side == "сверху":
        return sliver.crop((0, 0, width, height - pad))
    return sliver.crop((0, pad, width, height))


def _broad_detail(sliver: Image.Image) -> bool:
    """Детализация по большей части полосы, а не номер страницы в углу."""
    width, height = sliver.size
    if width < 8 or height < 8:
        return False
    if _stddev(sliver) < 14.0:
        return False
    parts = 8
    detailed = 0
    if height >= width:
        step = max(1, height // parts)
        for index in range(parts):
            top = index * step
            bottom = height if index == parts - 1 else min(height, (index + 1) * step)
            if bottom <= top:
                continue
            if _stddev(sliver.crop((0, top, width, bottom))) >= 12.0:
                detailed += 1
    else:
        step = max(1, width // parts)
        for index in range(parts):
            left = index * step
            right = width if index == parts - 1 else min(width, (index + 1) * step)
            if right <= left:
                continue
            if _stddev(sliver.crop((left, 0, right, height))) >= 12.0:
                detailed += 1
    return detailed >= 5


def _uneven_margin(
    first: Image.Image,
    second: Image.Image,
    first_title: str,
    second_title: str,
) -> list[str]:
    first = _outside_stroke(first, first_title)
    second = _outside_stroke(second, second_title)
    if min(first.size) < 8 or min(second.size) < 8:
        return []
    second_cmp = second.resize(first.size, Image.Resampling.BOX)
    first_std = _stddev(first)
    second_std = _stddev(second_cmp)
    findings: list[str] = []
    pairs = (
        (first_title, first, first_std, second_std),
        (second_title, second_cmp, second_std, first_std),
    )
    for title, sliver, own_std, other_std in pairs:
        if own_std >= 18.0 and other_std <= 11.0 and _broad_detail(sliver):
            findings.append(
                "у края "
                f"{title} в поле рамки уже виден детализированный фрагмент "
                "соседней страницы. Кадрирование не выполнялось"
            )
    return findings


def detect_neighbor_fragments(image: Image.Image) -> list[str]:
    """Ищет фрагмент соседней страницы у края. Рамку и номер не вырезает."""
    rgb, _scale = _analysis_image(image)
    width, height = rgb.size
    if width < 64 or height < 64:
        return []
    columns = _axis_energy(rgb, horizontal=True)
    rows = _axis_energy(rgb, horizontal=False)
    left, right = _edge_peaks(columns)
    top, bottom = _edge_peaks(rows)

    def opposite_inset(index: int, count: int) -> int:
        return (count - 1) - index

    frame = False
    frame_x = 0
    frame_y = 0
    if None not in (left, right, top, bottom):
        tolerance_x = max(20, int(width * 0.04))
        tolerance_y = max(20, int(height * 0.04))
        right_inset = opposite_inset(right, len(columns))
        bottom_inset = opposite_inset(bottom, len(rows))
        if abs(left - right_inset) <= tolerance_x and abs(top - bottom_inset) <= tolerance_y:
            frame = True
            frame_x = min(left, right_inset)
            frame_y = min(top, bottom_inset)

    findings: list[str] = []
    if frame:
        # Симметричная рамка — часть иллюстрации. Чужой фрагмент выдаёт только
        # сильное отличие одного поля от противоположного.
        if frame_x > 8:
            findings.extend(
                _uneven_margin(
                    rgb.crop((0, 0, frame_x, height)),
                    rgb.crop((width - frame_x, 0, width, height)),
                    "слева",
                    "справа",
                )
            )
        if frame_y > 8:
            findings.extend(
                _uneven_margin(
                    rgb.crop((0, 0, width, frame_y)),
                    rgb.crop((0, height - frame_y, width, height)),
                    "сверху",
                    "снизу",
                )
            )
        return findings

    # Тонкая линия у самого края — декоративная рамка, не фрагмент соседней страницы.
    min_x = max(24, int(width * 0.04))
    min_y = max(24, int(height * 0.04))
    candidates = (
        ("слева", left, rgb.crop((0, 0, left, height)) if left and left >= min_x else None),
        (
            "справа",
            opposite_inset(right, len(columns)) if right is not None else None,
            rgb.crop((width - opposite_inset(right, len(columns)), 0, width, height))
            if right is not None and opposite_inset(right, len(columns)) >= min_x
            else None,
        ),
        ("сверху", top, rgb.crop((0, 0, width, top)) if top and top >= min_y else None),
        (
            "снизу",
            opposite_inset(bottom, len(rows)) if bottom is not None else None,
            rgb.crop((0, height - opposite_inset(bottom, len(rows)), width, height))
            if bottom is not None and opposite_inset(bottom, len(rows)) >= min_y
            else None,
        ),
    )
    for title, _inset, sliver in candidates:
        if sliver is not None and _broad_detail(_outside_stroke(sliver, title)):
            findings.append(
                "у края "
                f"{title} резкий шов и фрагмент, не похожий на ровное поле рамки. "
                "Возможна часть соседней страницы. Автоматически не обрезалось"
            )
    return findings


def has_transparency(image: Image.Image) -> bool:
    if image.mode in ("RGBA", "LA", "PA"):
        low, _high = image.getchannel("A").getextrema()
        return low < 255
    if image.mode == "P" and "transparency" in image.info:
        low, _high = image.convert("RGBA").getchannel("A").getextrema()
        return low < 255
    return False


def aspect_delta(width: int, height: int) -> float:
    if width <= 0 or height <= 0:
        raise ConversionError("пустой размер изображения")
    return abs((width / height) - TARGET_RATIO) / TARGET_RATIO


def _profile_description(icc: bytes) -> str:
    profile = ImageCms.ImageCmsProfile(BytesIO(icc))
    return ImageCms.getProfileDescription(profile).strip()


def _is_srgb_description(description: str) -> bool:
    compact = "".join(description.lower().split())
    return "srgb" in compact


def convert_to_srgb(image: Image.Image) -> tuple[Image.Image, str]:
    """Переводит кадр в RGB/sRGB, не подменяя цвета в пределах охвата."""
    icc = image.info.get("icc_profile")
    mode = image.mode
    if mode == "CMYK" and not icc:
        raise ConversionError(
            "CMYK без встроенного профиля: перевод в sRGB изменил бы цвета"
        )
    if mode not in (
        "RGB",
        "RGBA",
        "L",
        "LA",
        "P",
        "PA",
        "CMYK",
        "YCbCr",
        "I",
        "I;16",
        "I;16B",
        "I;16L",
        "I;16N",
    ):
        raise ConversionError(
            f"цветовой режим {mode} нельзя безопасно перевести в sRGB"
        )

    working = image
    if mode == "P":
        working = image.convert("RGB")
    elif mode == "PA":
        working = image.convert("RGBA").convert("RGB")
    elif mode == "RGBA":
        working = image.convert("RGB")
    elif mode == "LA":
        working = image.convert("L")
    elif mode in ("I", "I;16", "I;16B", "I;16L", "I;16N", "YCbCr"):
        working = image.convert("RGB")

    if icc:
        try:
            description = _profile_description(icc)
            source = ImageCms.ImageCmsProfile(BytesIO(icc))
        except Exception as exc:
            raise ConversionError(
                f"повреждён цветовой профиль, цвета нельзя сохранить достоверно ({exc})"
            ) from exc
        if _is_srgb_description(description) and working.mode in ("RGB", "L"):
            if working.mode != "RGB":
                working = working.convert("RGB")
            return working, f"цветовой профиль уже sRGB ({description})"
        output_mode = "RGB"
        try:
            converted = ImageCms.profileToProfile(
                working,
                source,
                ImageCms.ImageCmsProfile(ImageCms.createProfile("sRGB")),
                renderingIntent=ImageCms.Intent.RELATIVE_COLORIMETRIC,
                outputMode=output_mode,
            )
        except Exception as exc:
            raise ConversionError(
                f"не удалось перевести профиль «{description}» в sRGB ({exc})"
            ) from exc
        if converted.mode != "RGB":
            converted = converted.convert("RGB")
        return converted, (
            f"профиль «{description}» переведён в sRGB "
            "(relative colorimetric, без смены оформления)"
        )

    if working.mode != "RGB":
        working = working.convert("RGB")
    note = "встроенного профиля нет; файл принят как sRGB и профиль sRGB записан в JPEG"
    if mode == "L":
        note = "градации серого переведены в RGB и приняты как sRGB"
    elif mode == "P":
        note = "палитровый PNG переведён в RGB и принят как sRGB"
    return working, note


def apply_orientation(image: Image.Image) -> tuple[Image.Image, str]:
    icc = image.info.get("icc_profile")
    oriented = ImageOps.exif_transpose(image)
    if icc and "icc_profile" not in oriented.info:
        oriented.info["icc_profile"] = icc
    exif = image.getexif()
    orientation = exif.get(274, 1) if exif else 1
    if orientation not in (0, 1):
        return oriented, f"учтена EXIF-ориентация {orientation}"
    return oriented, "EXIF-ориентация обычная"


def resize_full_frame(image: Image.Image) -> tuple[Image.Image, str]:
    if image.size == (TARGET_W, TARGET_H):
        return image, "размер уже 2126×1535, повторное масштабирование не делалось"
    resized = image.resize((TARGET_W, TARGET_H), Image.Resampling.LANCZOS)
    return resized, (
        "весь исходный кадр масштабирован до 2126×1535 методом Lanczos, "
        "без обрезки, полей и дорисовки"
    )


def save_jpeg(image: Image.Image, destination: Path) -> None:
    if image.mode != "RGB" or image.size != (TARGET_W, TARGET_H):
        raise ConversionError("внутренний кадр не соответствует параметрам печати")
    destination.parent.mkdir(parents=True, exist_ok=True)
    image.save(
        destination,
        format="JPEG",
        quality=JPEG_QUALITY,
        subsampling=JPEG_SUBSAMPLING,
        dpi=DPI,
        icc_profile=SRGB_PROFILE_BYTES,
    )


def _jpeg_is_444(image: Image.Image) -> bool:
    layers = getattr(image, "layer", None)
    if not layers:
        return False
    return all(layer[1] == 1 and layer[2] == 1 for layer in layers)


def verify_jpeg(path: Path, expected: Image.Image) -> list[str]:
    """Повторно открывает JPEG и сверяет параметры печати и сам кадр."""
    with Image.open(path) as saved:
        saved.load()
        problems: list[str] = []
        if saved.format != "JPEG":
            problems.append(f"формат {saved.format}, ожидался JPEG")
        if saved.size != (TARGET_W, TARGET_H):
            problems.append(f"размер {saved.size[0]}×{saved.size[1]}, ожидалось 2126×1535")
        if saved.mode != "RGB":
            problems.append(f"режим {saved.mode}, ожидался RGB")
        dpi = saved.info.get("dpi")
        unit = saved.info.get("jfif_unit", 1)
        if (
            not dpi
            or len(dpi) != 2
            or abs(float(dpi[0]) - 300) > 0.1
            or abs(float(dpi[1]) - 300) > 0.1
            or unit != 1
        ):
            problems.append(f"DPI {dpi}, единица JFIF {unit}; ожидалось 300×300 dpi")
        if not _jpeg_is_444(saved):
            problems.append(f"chroma subsampling {getattr(saved, 'layer', None)}, ожидалось 4:4:4")
        icc = saved.info.get("icc_profile")
        if not icc:
            problems.append("в JPEG нет профиля sRGB")
        else:
            try:
                description = _profile_description(icc)
            except Exception as exc:
                problems.append(f"профиль JPEG не читается ({exc})")
            else:
                if not _is_srgb_description(description):
                    problems.append(f"профиль «{description}», ожидался sRGB")
        reloaded = saved.convert("RGB")
        difference = _mean_abs_diff(expected, reloaded)
        if difference > MAX_JPEG_MEAN_DIFF:
            problems.append(
                "сохранённый JPEG заметно отличается от исходной иллюстрации "
                f"(среднее отличие {difference:.2f})"
            )
        # Поля могли появиться только как ровная кромка, которой не было в кадре.
        if _edge_was_invented(expected, reloaded):
            problems.append("у сохранённого JPEG появилась кромка, которой не было в исходнике")
        if problems:
            raise ConversionError("; ".join(problems))
        dpi_text = f"{int(round(float(dpi[0])))}×{int(round(float(dpi[1])))}"
        return [
            f"проверка: {saved.size[0]}×{saved.size[1]}, JPEG, RGB, DPI {dpi_text}, 4:4:4, sRGB",
            f"соответствие иллюстрации: среднее отличие от кадра до сжатия {difference:.3f}",
            "поля не добавлялись: в файл записан только исходный кадр целиком",
        ]


def _edge_strip(image: Image.Image, side: str, thickness: int = 2) -> Image.Image:
    width, height = image.size
    if side == "left":
        return image.crop((0, 0, thickness, height))
    if side == "right":
        return image.crop((width - thickness, 0, width, height))
    if side == "top":
        return image.crop((0, 0, width, thickness))
    return image.crop((0, height - thickness, width, height))


def _edge_was_invented(expected: Image.Image, actual: Image.Image) -> bool:
    for side in ("left", "right", "top", "bottom"):
        if _mean_abs_diff(_edge_strip(expected, side), _edge_strip(actual, side)) > 8.0:
            return True
    return False


def _output_name(source: Path) -> str:
    return f"{source.stem}.jpg"


def process_file(
    source: Path,
    output_dir: Path,
    reserved_names: set[str],
    protected_names: set[str],
) -> ItemResult:
    result = ItemResult(source_name=source.name, status="manual")
    destination_name = _output_name(source)
    destination = output_dir / destination_name
    if destination_name.lower() in protected_names and destination.is_file():
        result.status = "success"
        result.output_name = destination_name
        result.lines.append("файл уже есть в NetPrint_ready и не перезаписывался")
        reserved_names.add(destination_name.lower())
        return result
    try:
        with Image.open(source) as opened:
            opened.load()
            frames = getattr(opened, "n_frames", 1)
            if frames and frames > 1:
                result.lines.append(
                    f"в файле {frames} кадров. В печать ушёл бы только один, поэтому файл пропущен"
                )
                return result
            oriented, orientation_note = apply_orientation(opened)
            result.lines.append(
                f"исходник: {opened.width}×{opened.height}, режим {opened.mode}; "
                f"после EXIF: {oriented.width}×{oriented.height}. {orientation_note}"
            )
            reasons: list[str] = []
            if has_transparency(oriented):
                reasons.append(
                    "есть прозрачные пиксели. JPEG нельзя сохранить без придуманного фона, "
                    "поэтому файл пропущен"
                )
            try:
                delta = aspect_delta(oriented.width, oriented.height)
            except ConversionError as exc:
                reasons.append(str(exc))
                delta = None
            if delta is not None:
                percent = delta * 100
                result.lines.append(f"расхождение пропорций с 2126:1535 — {percent:.2f}%")
            reasons.extend(detect_repeated_bands(oriented))
            reasons.extend(detect_neighbor_fragments(oriented))
            try:
                converted, color_note = convert_to_srgb(oriented)
            except ConversionError as exc:
                reasons.append(str(exc))
                converted = None
                color_note = ""
            if reasons or converted is None:
                result.lines.extend(reasons)
                result.lines.append("файл пропущен, в NetPrint_ready ничего не записано")
                return result

            prepared, resize_note = resize_full_frame(converted)
            result.lines.append(color_note)
            result.lines.append(resize_note)
            destination_name = _output_name(source)
            if destination_name.lower() in reserved_names:
                result.lines.append(
                    f"имя {destination_name} уже занято другим исходником в этой партии. "
                    "Файл пропущен, чтобы не смешать страницы"
                )
                return result
            destination = output_dir / destination_name
            save_jpeg(prepared, destination)
            try:
                result.lines.extend(verify_jpeg(destination, prepared))
            except ConversionError:
                destination.unlink(missing_ok=True)
                raise
            reserved_names.add(destination_name.lower())
            result.status = "success"
            result.output_name = destination_name
            return result
    except ConversionError as exc:
        result.status = "error"
        result.lines.append(str(exc))
        return result
    except (UnidentifiedImageError, OSError, Image.DecompressionBombError) as exc:
        result.status = "error"
        result.lines.append(str(exc))
        return result


def _supported(path: Path) -> bool:
    return path.is_file() and path.suffix.lower() in SUPPORTED_EXTENSIONS


def process_directory(input_dir: Path, output_dir: Path) -> BatchResult:
    if not input_dir.is_dir():
        raise FileNotFoundError(f"папка с исходниками не найдена: {input_dir}")
    input_resolved = input_dir.resolve()
    output_resolved = output_dir.resolve()
    if input_resolved == output_resolved or output_resolved.is_relative_to(input_resolved):
        raise ConversionError(
            "папка результата не должна совпадать с папкой исходников и не должна лежать внутри неё"
        )
    if input_resolved.is_relative_to(output_resolved):
        raise ConversionError("папка исходников не должна лежать внутри папки результата")
    output_dir.mkdir(parents=True, exist_ok=True)

    files = sorted(
        (path for path in input_dir.iterdir() if _supported(path) and not path.name.startswith(".")),
        key=lambda path: path.name.lower(),
    )
    ignored = sorted(
        path.name
        for path in input_dir.iterdir()
        if path.is_file()
        and not path.name.startswith(".")
        and path.suffix.lower() not in SUPPORTED_EXTENSIONS
    )
    reserved: set[str] = set()
    protected = {
        path.name.lower()
        for path in output_dir.iterdir()
        if path.is_file() and not path.name.startswith(".")
    }
    items = [process_file(path, output_dir, reserved, protected) for path in files]
    return BatchResult(items=items, ignored=ignored)


def render_report(batch: BatchResult, input_dir: Path, output_dir: Path) -> str:
    moment = datetime.now().astimezone().strftime("%Y-%m-%d %H:%M:%S %Z")
    lines = [
        "Подготовка иллюстраций к печати NetPrint",
        f"Дата: {moment}",
        f"Исходники: {input_dir}",
        f"Готовые файлы: {output_dir}",
        "Параметры: 2126×1535 px, JPEG, sRGB, quality=100, subsampling=4:4:4, DPI 300×300",
        "Формат печати: 18×13 см, горизонтальный.",
        "Весь исходный кадр масштабируется до 2126×1535 методом Lanczos при любых пропорциях.",
        "Поля не добавляются, холст не расширяется, рамка не обрезается, края не дублируются.",
        "Повторы у краёв и фрагменты соседних страниц автоматически не исправляются.",
        "Уже готовый файл в NetPrint_ready не перезаписывается.",
        "Оригиналы не перезаписываются.",
        "",
        f"УСПЕШНО ОБРАБОТАНЫ ({len(batch.successes)}):",
    ]
    if batch.successes:
        for item in batch.successes:
            lines.append(f"- {item.source_name} → {item.output_name}")
            lines.extend(f"  {line}" for line in item.lines)
    else:
        lines.append("- нет")
    lines.append("")
    lines.append(f"ТРЕБУЮТ РУЧНОЙ ПРОВЕРКИ ({len(batch.manual)}):")
    if batch.manual:
        for item in batch.manual:
            lines.append(f"- {item.source_name}")
            lines.extend(f"  {line}" for line in item.lines)
    else:
        lines.append("- нет")
    lines.append("")
    lines.append(f"ОШИБКИ ({len(batch.errors)}):")
    if batch.errors:
        for item in batch.errors:
            lines.append(f"- {item.source_name}")
            lines.extend(f"  {line}" for line in item.lines)
    else:
        lines.append("- нет")
    if batch.ignored:
        lines.append("")
        lines.append("Пропущены файлы неподдерживаемых форматов:")
        lines.extend(f"- {name}" for name in batch.ignored)
    lines.append("")
    lines.append(
        "Итого: "
        f"успешно {len(batch.successes)}, "
        f"ручная проверка {len(batch.manual)}, "
        f"ошибки {len(batch.errors)}."
    )
    return "\n".join(lines) + "\n"


def write_report(report_path: Path, text: str) -> None:
    report_path.parent.mkdir(parents=True, exist_ok=True)
    report_path.write_text(text, encoding="utf-8")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Подготовка иллюстраций фотокниги к печати в NetPrint.",
    )
    parser.add_argument(
        "input",
        nargs="?",
        default="input",
        help="папка с исходниками PNG, WEBP, JPG, JPEG (по умолчанию ./input)",
    )
    parser.add_argument(
        "-o",
        "--output",
        default="NetPrint_ready",
        help="папка для готовых JPEG (по умолчанию ./NetPrint_ready)",
    )
    parser.add_argument(
        "-r",
        "--report",
        default="report.txt",
        help="путь к отчёту (по умолчанию ./report.txt)",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    if hasattr(sys.stdout, "reconfigure"):
        try:
            sys.stdout.reconfigure(encoding="utf-8")
        except Exception:
            pass
    args = build_parser().parse_args(argv)
    input_dir = Path(args.input)
    output_dir = Path(args.output)
    report_path = Path(args.report)
    try:
        batch = process_directory(input_dir, output_dir)
    except (FileNotFoundError, ConversionError) as exc:
        print(exc, file=sys.stderr)
        return 1
    text = render_report(batch, input_dir, output_dir)
    write_report(report_path, text)
    print(text, end="")
    print(f"Отчёт записан: {report_path}")
    return 1 if batch.errors else 0


if __name__ == "__main__":
    raise SystemExit(main())
