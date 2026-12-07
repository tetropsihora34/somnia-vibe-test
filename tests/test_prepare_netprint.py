import tempfile
import unittest
from io import BytesIO
from pathlib import Path

from PIL import Image, ImageCms, ImageDraw, ImageOps

from prepare_netprint import (
    TARGET_H,
    TARGET_RATIO,
    TARGET_W,
    detect_neighbor_fragments,
    detect_repeated_bands,
    process_directory,
)


def _ratio_size(height: int, factor: float = 1.0) -> tuple[int, int]:
    width = max(1, round(height * TARGET_RATIO * factor))
    return width, height


def _page(size: tuple[int, int], number: str = "12") -> Image.Image:
    width, height = size
    image = Image.new("RGB", size, (255, 246, 230))
    draw = ImageDraw.Draw(image)
    margin = max(12, width // 28)
    draw.rounded_rectangle(
        (margin, margin, width - margin - 1, height - margin - 1),
        radius=max(8, margin // 2),
        outline=(90, 50, 30),
        width=max(4, margin // 4),
    )
    draw.ellipse(
        (width * 0.32, height * 0.22, width * 0.68, height * 0.78),
        fill=(255, 206, 176),
    )
    draw.ellipse((width * 0.40, height * 0.38, width * 0.46, height * 0.48), fill=(30, 30, 30))
    draw.ellipse((width * 0.54, height * 0.38, width * 0.60, height * 0.48), fill=(30, 30, 30))
    draw.pieslice(
        (width * 0.42, height * 0.48, width * 0.58, height * 0.62),
        20,
        160,
        fill=(190, 70, 80),
    )
    draw.text((width - margin * 4, height - margin * 3), number, fill=(40, 40, 40))
    return image


class PrepareNetprintTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.input = self.root / "input"
        self.output = self.root / "NetPrint_ready"
        self.input.mkdir()

    def tearDown(self) -> None:
        self.temp.cleanup()

    def _run(self):
        return process_directory(self.input, self.output)

    def test_direct_resize_within_one_percent(self) -> None:
        size = _ratio_size(400, 1.005)
        page = _page(size, "3")
        page.save(self.input / "within.png")
        batch = self._run()
        self.assertEqual([item.source_name for item in batch.successes], ["within.png"])
        self.assertEqual(batch.manual, [])
        saved = Image.open(self.output / "within.jpg")
        saved.load()
        self.assertEqual(saved.size, (TARGET_W, TARGET_H))
        self.assertEqual(saved.format, "JPEG")
        self.assertEqual(saved.mode, "RGB")
        self.assertEqual(tuple(round(value) for value in saved.info["dpi"]), (300, 300))
        self.assertEqual(saved.info["jfif_unit"], 1)
        self.assertTrue(all(layer[1] == 1 and layer[2] == 1 for layer in saved.layer))
        description = ImageCms.getProfileDescription(
            ImageCms.ImageCmsProfile(BytesIO(saved.info["icc_profile"]))
        )
        self.assertIn("sRGB", description)
        original = self.input / "within.png"
        self.assertTrue(original.exists())
        self.assertEqual(original.read_bytes()[:8], b"\x89PNG\r\n\x1a\n")

    def test_exact_target_size_keeps_corner_blocks(self) -> None:
        page = _page((TARGET_W, TARGET_H), "7")
        draw = ImageDraw.Draw(page)
        draw.rectangle((0, 0, 15, 15), fill=(12, 34, 56))
        draw.rectangle((TARGET_W - 16, TARGET_H - 16, TARGET_W - 1, TARGET_H - 1), fill=(200, 10, 20))
        page.save(self.input / "exact.png")
        batch = self._run()
        self.assertEqual(len(batch.successes), 1)
        saved = Image.open(self.output / "exact.jpg")
        self.assertLess(max(abs(a - b) for a, b in zip(saved.getpixel((8, 8)), (12, 34, 56))), 5)
        self.assertLess(
            max(abs(a - b) for a, b in zip(saved.getpixel((TARGET_W - 8, TARGET_H - 8)), (200, 10, 20))),
            5,
        )

    def test_any_aspect_is_resized_without_crop_or_padding(self) -> None:
        width, height = 480, 200
        image = Image.new("RGB", (width, height), (0, 0, 255))
        draw = ImageDraw.Draw(image)
        draw.rectangle((0, 0, width // 2, height), fill=(220, 20, 20))
        image.save(self.input / "wide.png")
        batch = self._run()
        self.assertEqual([item.source_name for item in batch.successes], ["wide.png"])
        saved = Image.open(self.output / "wide.jpg")
        self.assertEqual(saved.size, (TARGET_W, TARGET_H))
        self.assertGreater(saved.getpixel((4, TARGET_H // 2))[0], 150)
        self.assertGreater(saved.getpixel((TARGET_W - 4, TARGET_H // 2))[2], 150)
        self.assertGreater(abs((width / height) - TARGET_RATIO) / TARGET_RATIO, 0.01)

    def test_existing_output_is_not_overwritten(self) -> None:
        _page(_ratio_size(240)).save(self.input / "kept.png")
        self.output.mkdir()
        sentinel = self.output / "kept.jpg"
        sentinel.write_bytes(b"already-ready")
        batch = self._run()
        self.assertEqual(len(batch.successes), 1)
        self.assertEqual(sentinel.read_bytes(), b"already-ready")
        self.assertTrue(any("не перезаписывался" in line for line in batch.successes[0].lines))

    def test_exif_orientation_is_applied_before_aspect_check(self) -> None:
        stored = Image.new("RGB", (TARGET_H, TARGET_W), (240, 230, 210))
        draw = ImageDraw.Draw(stored)
        draw.rectangle((40, 40, 200, 400), fill=(20, 80, 160))
        exif = Image.Exif()
        exif[274] = 6
        stored.save(self.input / "turned.jpg", exif=exif, quality=95)
        batch = self._run()
        self.assertEqual([item.source_name for item in batch.successes], ["turned.jpg"])
        with Image.open(self.output / "turned.jpg") as saved:
            self.assertEqual(saved.size, (TARGET_W, TARGET_H))
            self.assertEqual(ImageOps.exif_transpose(saved).size, saved.size)

    def test_transparency_is_not_flattened(self) -> None:
        image = Image.new("RGBA", _ratio_size(300), (255, 255, 255, 255))
        image.putpixel((10, 10), (255, 0, 0, 0))
        image.save(self.input / "alpha.png")
        batch = self._run()
        self.assertEqual(len(batch.manual), 1)
        self.assertFalse((self.output / "alpha.jpg").exists())
        self.assertTrue(any("прозрач" in line for line in batch.manual[0].lines))

    def test_opaque_webp_is_accepted(self) -> None:
        _page(_ratio_size(280)).save(self.input / "sheet.webp", lossless=True)
        batch = self._run()
        self.assertEqual(len(batch.successes), 1)
        self.assertTrue((self.output / "sheet.jpg").exists())

    def test_repeated_edge_band_is_not_repaired(self) -> None:
        page = _page((TARGET_W, TARGET_H))
        pixels = page.load()
        for y in range(TARGET_H):
            for x in range(48):
                pixels[x, y] = pixels[x + 48, y]
        self.assertTrue(detect_repeated_bands(page))
        page.save(self.input / "cloned.png")
        batch = self._run()
        self.assertEqual(len(batch.manual), 1)
        self.assertFalse((self.output / "cloned.jpg").exists())
        self.assertTrue(any("повторяющ" in line for line in batch.manual[0].lines))

    def test_full_page_stripes_are_not_treated_as_edge_clone(self) -> None:
        width, height = _ratio_size(320)
        image = Image.new("RGB", (width, height), (255, 255, 255))
        pixels = image.load()
        for y in range(height):
            for x in range(width):
                if (x // 8) % 2 == 0:
                    pixels[x, y] = (20, 20, 20)
        self.assertEqual(detect_repeated_bands(image), [])

    def test_clean_frame_and_page_number_pass(self) -> None:
        page = _page(_ratio_size(420), "15")
        draw = ImageDraw.Draw(page)
        draw.text((4, page.height - 14), "15", fill=(20, 20, 20))
        self.assertEqual(detect_neighbor_fragments(page), [])
        self.assertEqual(detect_repeated_bands(page), [])
        page.save(self.input / "framed.png")
        batch = self._run()
        self.assertEqual(len(batch.successes), 1)

    def test_symmetric_ornament_stays_in_print(self) -> None:
        width, height = _ratio_size(360)
        image = Image.new("RGB", (width, height), (255, 250, 240))
        pixels = image.load()
        border = 22
        for y in range(height):
            for x in range(width):
                on_border = x < border or x >= width - border or y < border or y >= height - border
                if on_border and (x // 4 + y // 4) % 2 == 0:
                    pixels[x, y] = (150, 90, 40)
        draw = ImageDraw.Draw(image)
        draw.ellipse((width * 0.3, height * 0.25, width * 0.7, height * 0.75), fill=(255, 210, 180))
        self.assertEqual(detect_neighbor_fragments(image), [])
        image.save(self.input / "ornament.png")
        batch = self._run()
        self.assertEqual(len(batch.successes), 1)

    def test_thin_bottom_frame_is_not_a_neighbor_page(self) -> None:
        page = _page(_ratio_size(420), "13")
        width, height = page.size
        pixels = page.load()
        for y in range(height - 12, height):
            for x in range(width):
                pixels[x, y] = ((x * 17 + y * 9) % 255, 120, 40)
        draw = ImageDraw.Draw(page)
        draw.line((0, height - 13, width, height - 13), fill=(30, 22, 8), width=2)
        self.assertEqual(detect_neighbor_fragments(page), [])

    def test_neighbor_page_fragment_is_not_cropped(self) -> None:
        page = _page((TARGET_W, TARGET_H), "4")
        pixels = page.load()
        for y in range(TARGET_H):
            for x in range(100):
                pixels[x, y] = ((x * 13 + y * 7) % 255, (x * 3) % 255, (y * 5) % 255)
            for x in range(100, 108):
                pixels[x, y] = (0, 0, 0)
        self.assertTrue(detect_neighbor_fragments(page))
        page.save(self.input / "spread.png")
        batch = self._run()
        self.assertEqual(len(batch.manual), 1)
        self.assertFalse((self.output / "spread.jpg").exists())

    def test_cmyk_without_profile_is_manual(self) -> None:
        Image.new("CMYK", _ratio_size(240), (0, 20, 10, 0)).save(
            self.input / "print.jpg",
            quality=90,
        )
        batch = self._run()
        self.assertEqual(len(batch.manual), 1)
        self.assertFalse((self.output / "print.jpg").exists())
        self.assertTrue(any("CMYK" in line for line in batch.manual[0].lines))

    def test_unsupported_file_is_listed_and_originals_stay(self) -> None:
        (self.input / "notes.txt").write_text("не картинка", encoding="utf-8")
        _page(_ratio_size(240)).save(self.input / "ok.PNG")
        before = (self.input / "ok.PNG").read_bytes()
        batch = self._run()
        self.assertEqual(batch.ignored, ["notes.txt"])
        self.assertEqual(len(batch.successes), 1)
        self.assertEqual((self.input / "ok.PNG").read_bytes(), before)
        self.assertTrue((self.output / "ok.jpg").exists())
        self.assertFalse((self.input / "ok.jpg").exists())

    def test_output_directory_inside_input_is_rejected(self) -> None:
        with self.assertRaises(Exception):
            process_directory(self.input, self.input / "NetPrint_ready")

    def test_two_sources_do_not_overwrite_one_output(self) -> None:
        _page(_ratio_size(260)).save(self.input / "same.png")
        _page(_ratio_size(260)).save(self.input / "same.jpeg")
        batch = self._run()
        success = [item for item in batch.items if item.status == "success"]
        manual = [item for item in batch.items if item.status == "manual"]
        self.assertEqual(len(success), 1)
        self.assertEqual(len(manual), 1)
        self.assertTrue(any("уже занято" in line for line in manual[0].lines))
        self.assertTrue((self.output / "same.jpg").exists())


if __name__ == "__main__":
    unittest.main()
