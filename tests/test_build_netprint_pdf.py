import tempfile
import unittest
from pathlib import Path

import pikepdf
from PIL import Image

from build_netprint_pdf import (
    BACK_BOX,
    COVER_MM,
    COVER_PX,
    FRONT_BOX,
    PAGE_MM,
    _add_image_page,
    build_cover,
    mm_to_pt,
)


class BuildNetprintPdfTests(unittest.TestCase):
    def test_cover_keeps_both_illustrations_on_their_boards(self) -> None:
        front = Image.new("RGB", (40, 30), (10, 20, 220))
        back = Image.new("RGB", (40, 30), (220, 30, 10))
        cover = build_cover(front, back)
        self.assertEqual(cover.size, COVER_PX)
        back_pixel = cover.getpixel((BACK_BOX[0] + 20, BACK_BOX[1] + 20))
        front_pixel = cover.getpixel((FRONT_BOX[0] + 20, FRONT_BOX[1] + 20))
        self.assertGreater(back_pixel[0], 180)
        self.assertGreater(front_pixel[2], 180)
        # Зона загиба слева залита цветом оборота, а не белым полем.
        self.assertGreater(cover.getpixel((2, COVER_PX[1] // 2))[0], 180)

    def test_pdf_is_rgb_and_uses_an_accepted_version(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "book.pdf"
            pdf = pikepdf.Pdf.new()
            red_top = Image.new("RGB", (30, 20), (0, 0, 255))
            draw_top = Image.new("RGB", (30, 10), (255, 0, 0))
            red_top.paste(draw_top, (0, 0))
            _add_image_page(pdf, red_top, PAGE_MM)
            _add_image_page(pdf, Image.new("RGB", COVER_PX, (0, 128, 0)), COVER_MM)
            pdf.save(path, min_version="1.4")
            opened = pikepdf.open(path)
            version = str(opened.pdf_version)
            self.assertIn(version, {"1.4", "1.5", "1.6", "1.7"})
            self.assertEqual(len(opened.pages), 2)
            first = opened.pages[0]
            box = [float(value) for value in first.MediaBox]
            self.assertAlmostEqual(box[2] - box[0], mm_to_pt(PAGE_MM[0]), places=2)
            self.assertAlmostEqual(box[3] - box[1], mm_to_pt(PAGE_MM[1]), places=2)
            image = first.Resources.XObject.Im0
            self.assertEqual(int(image.Width), 30)
            self.assertEqual(int(image.Height), 20)
            self.assertEqual(int(image.BitsPerComponent), 8)
            self.assertEqual(str(image.ColorSpace), "/DeviceRGB")


if __name__ == "__main__":
    unittest.main()
