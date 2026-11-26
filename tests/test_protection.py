import unittest

import pymupdf

from babeldoc.format.pdf.content_protection import detect_regions


class ProtectionTests(unittest.TestCase):
    def test_headers_footnotes_code_and_reference_boundaries(self):
        with pymupdf.open() as pdf:
            for i in range(4):
                page = pdf.new_page()
                page.insert_text((72, 35), "Repeated paper header")
                page.insert_text((72, 790), "This footnote explains why the method works.")
                page.insert_text((295, 820), str(i + 1))
            pdf[0].insert_text((72, 200), "def example():\n    result = process(data)\n    return result", fontname="cour", fontsize=10)
            pdf[1].insert_text((72, 200), "References", fontname="hebo", fontsize=14)
            pdf[1].insert_text((72, 230), "[1] First Author. A paper title. 2025.\n[2] Second Author. Another paper. 2024.")
            pdf[2].insert_text((72, 200), "[3] Third Author. More bibliography. 2023.")
            pdf[3].insert_text((72, 200), "Appendix A: Implementation", fontname="hebo", fontsize=16)
            pdf[3].insert_text((72, 230), "This appendix contains English prose to translate.")
            detected = detect_regions(pdf)
            for page, regions in zip(pdf, detected):
                running = [pymupdf.Rect(r["bbox"]) for r in regions if r["reason"] == "running-matter"]
                self.assertTrue(any(r.contains(pymupdf.Point(100, 32)) for r in running))
                self.assertFalse(any(r.contains(pymupdf.Point(150, 787)) for r in running))
            self.assertTrue(any(r["reason"] == "code-font-syntax" for r in detected[0]))
            self.assertTrue(any(r["reason"] == "references-section" for r in detected[1]))
            self.assertTrue(any(r["reason"] == "references-section" for r in detected[2]))
            appendix_references = [pymupdf.Rect(r["bbox"]) for r in detected[3] if r["reason"] == "references-section"]
            self.assertFalse(any(r.contains(pymupdf.Point(100, 227)) for r in appendix_references))

    def test_three_line_table_is_protected_without_grid(self):
        with pymupdf.open() as pdf:
            page = pdf.new_page()
            for y in [100, 125, 170]:
                page.draw_line((72, y), (400, y))
            page.insert_text((80, 117), "Method                    Accuracy")
            page.insert_text((80, 143), "Baseline                  85.5")
            page.insert_text((80, 162), "Proposed                  91.2")
            regions = detect_regions(pdf)[0]
            self.assertTrue(any(r["reason"] == "table-ruling" for r in regions))
