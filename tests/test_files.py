"""Offline tests for L4 Phase 1: readers, library, two-stage upload, worker, selection, and chat commands.

    python -B -m unittest tests.test_files
"""
from __future__ import annotations

import contextlib
import io
import json
import os
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from prism import (
    ContextManager,
    FakeCardWriter,
    FileManager,
    FileRetryError,
    FileSelection,
    FilesConfig,
    KeywordRouter,
    KeywordSegmenter,
    L1,
    L1FullError,
    L2,
    L3,
    LibraryStore,
    Message,
    PageBlock,
    PageTable,
    ReaderError,
    SelectedSection,
    SessionManager,
    Store,
    TopicIndex,
    TopicTable,
    estimate_tokens,
    read_document,
    split_into_sections,
    supported_extensions,
)
from prism.chat import Chat, GeminiReply
from prism.files import EmbedWorker, REFERENCE_HEADER, mentions_this_file
from prism.readers import build_basic_card, format_card_text
from prism.storage import L4, library as library_mod
from tests.fulltest import ScriptedRouter, ScriptedSegmenter
from tests.test_l3 import words_embedder

ROOT = Path(__file__).resolve().parents[1]


def _pdf_escape(text: str) -> str:
    return text.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")


def make_pdf(path: Path, pages: list[str]) -> Path:
    """Create a valid minimal PDF 1.4 file with one text stream per page (no extra deps)."""
    objs: list[bytes] = []

    def add_obj(body: bytes) -> int:
        objs.append(body)
        return len(objs)

    # 1: Catalog, 2: Pages (placeholders), 3: Font
    add_obj(b"")
    add_obj(b"")
    font_id = add_obj(b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>")

    page_ids: list[int] = []
    for text in pages:
        lines = text.splitlines() or [""]
        cmds = ["BT", "/F1 11 Tf", "50 760 Td", "14 TL"]
        for i, line in enumerate(lines):
            esc = _pdf_escape(line)
            cmds.append(f"({esc}) Tj" if i == 0 else f"T* ({esc}) Tj")
        cmds.append("ET")
        stream = "\n".join(cmds).encode("latin-1", "replace")
        content_id = add_obj(
            f"<< /Length {len(stream)} >>\nstream\n".encode("ascii") + stream + b"\nendstream"
        )
        page_id = add_obj(
            f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] "
            f"/Resources << /Font << /F1 {font_id} 0 R >> >> /Contents {content_id} 0 R >>".encode("ascii")
        )
        page_ids.append(page_id)

    kids = " ".join(f"{pid} 0 R" for pid in page_ids)
    objs[0] = b"<< /Type /Catalog /Pages 2 0 R >>"
    objs[1] = f"<< /Type /Pages /Kids [{kids}] /Count {len(page_ids)} >>".encode("ascii")

    buf = bytearray(b"%PDF-1.4\n")
    offsets = [0]
    for i, body in enumerate(objs, start=1):
        offsets.append(len(buf))
        buf.extend(f"{i} 0 obj\n".encode("ascii"))
        buf.extend(body)
        buf.extend(b"\nendobj\n")

    xref_pos = len(buf)
    buf.extend(f"xref\n0 {len(objs) + 1}\n".encode("ascii"))
    buf.extend(b"0000000000 65535 f \n")
    for off in offsets[1:]:
        buf.extend(f"{off:010d} 00000 n \n".encode("ascii"))
    buf.extend(
        f"trailer\n<< /Size {len(objs) + 1} /Root 1 0 R >>\nstartxref\n{xref_pos}\n%%EOF\n".encode("ascii")
    )
    path.write_bytes(bytes(buf))
    return path


def make_image_pdf(path: Path, text: str) -> Path:
    """Create one image-only PDF page containing large, OCR-friendly text."""
    from PIL import Image, ImageDraw, ImageFont

    image = Image.new("RGB", (1800, 360), "white")
    ImageDraw.Draw(image).text(
        (60, 120),
        text,
        fill="black",
        font=ImageFont.load_default(size=72),
    )
    jpeg = io.BytesIO()
    image.save(jpeg, format="JPEG", quality=95)
    image.close()
    image_data = jpeg.getvalue()
    content = b"q\n612 0 0 122 0 0 cm\n/Im0 Do\nQ"
    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 122] "
        b"/Resources << /XObject << /Im0 5 0 R >> >> /Contents 4 0 R >>",
        f"<< /Length {len(content)} >>\nstream\n".encode("ascii")
        + content
        + b"\nendstream",
        f"<< /Type /XObject /Subtype /Image /Width 1800 /Height 360 "
        f"/ColorSpace /DeviceRGB /BitsPerComponent 8 /Filter /DCTDecode "
        f"/Length {len(image_data)} >>\nstream\n".encode("ascii")
        + image_data
        + b"\nendstream",
    ]
    buf = bytearray(b"%PDF-1.4\n")
    offsets = [0]
    for number, body in enumerate(objects, start=1):
        offsets.append(len(buf))
        buf.extend(f"{number} 0 obj\n".encode("ascii"))
        buf.extend(body)
        buf.extend(b"\nendobj\n")
    xref_pos = len(buf)
    buf.extend(f"xref\n0 {len(objects) + 1}\n".encode("ascii"))
    buf.extend(b"0000000000 65535 f \n")
    for offset in offsets[1:]:
        buf.extend(f"{offset:010d} 00000 n \n".encode("ascii"))
    buf.extend(
        f"trailer\n<< /Size {len(objects) + 1} /Root 1 0 R >>\n"
        f"startxref\n{xref_pos}\n%%EOF\n".encode("ascii")
    )
    path.write_bytes(bytes(buf))
    return path


def merge_pdfs(paths: list[Path], target: Path) -> Path:
    from pypdf import PdfWriter

    writer = PdfWriter()
    for path in paths:
        writer.append(str(path))
    with target.open("wb") as stream:
        writer.write(stream)
    return target


class FilesCase(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp(prefix="prism_l4_test_"))
        self.docs = self.dir / "docs"
        self.docs.mkdir()
        self.managers: list[FileManager] = []
        self.stores: list[Store] = []
        self.addCleanup(self._cleanup)

    def _cleanup(self):
        for fm in self.managers:
            try:
                fm.close()
            except Exception:
                pass
        for st in self.stores:
            try:
                st.close()
            except Exception:
                pass
        shutil.rmtree(self.dir, ignore_errors=True)

    def make_files(
        self,
        embedder=words_embedder,
        config: FilesConfig | None = None,
        auto_start=False,
        card_writer=None,
    ) -> FileManager:
        fm = FileManager(
            self.dir,
            embedder=embedder,
            config=config,
            card_writer=card_writer,
            auto_start_worker=auto_start,
        )
        self.managers.append(fm)
        return fm

    def make_manager(
        self,
        fm: FileManager,
        cid: str = "chat1",
        *,
        max_tokens: int = 1200,
        reply_reserve: int = 0,
        decisions: dict | None = None,
        scores: dict | None = None,
        with_store: bool = True,
        with_l3: bool = False,
        **kw,
    ) -> ContextManager:
        store = Store(cid, self.dir) if with_store else None
        if store is not None:
            self.stores.append(store)
        l3 = L3(embedder=words_embedder, path=str(self.dir / "l3_chroma"), collection=f"l3-{cid}") if with_l3 else None
        seg = ScriptedSegmenter(decisions or {})
        rt = ScriptedRouter(scores or {})
        mgr = ContextManager(
            l1=L1(max_tokens),
            l2=L2(),
            topics=TopicTable(),
            page_table=PageTable(),
            segmenter=seg,
            router=rt,
            card_writer=FakeCardWriter(),
            reply_reserve=reply_reserve,
            l3=l3,
            store=store,
            files=fm,
            chat_id=cid,
            **kw,
        )
        mgr.turn = 0
        return mgr

    def say(self, mgr: ContextManager, text: str, reply: str | None = None):
        mgr.turn += 1
        mgr.segmenter.turn = mgr.router.turn = mgr.turn
        prompt = mgr.prepare_context(text)
        if reply is not None:
            mgr.record_reply(reply)
        return prompt


class ReaderTests(FilesCase):
    def test_upload_rejects_source_change_during_read(self):
        path = self.docs / "changing.txt"
        path.write_text("stable source text", encoding="utf-8")
        fm = self.make_files(embedder=None)
        original = read_document

        def mutate(path_arg):
            pieces = original(path_arg)
            path_arg.write_text("changed after reading", encoding="utf-8")
            return pieces

        with patch("prism.files.read_document", side_effect=mutate):
            with self.assertRaises(ReaderError):
                fm.upload(path, chat_id="chat1", start_worker=False)

        self.assertEqual(fm.library.list_files(), [])

    def test_text_and_csv_reader_reject_oversized_files(self):
        text_path = self.docs / "oversized.txt"
        text_path.write_text("x" * 20, encoding="utf-8")
        csv_path = self.docs / "oversized.csv"
        csv_path.write_text("x" * 20, encoding="utf-8")

        with patch("prism.readers.MAX_TEXT_FILE_BYTES", 10), \
             patch("prism.readers.MAX_CSV_FILE_BYTES", 10):
            with self.assertRaises(ReaderError):
                read_document(text_path)
            with self.assertRaises(ReaderError):
                read_document(csv_path)

    def test_markdown_sections_never_cross_headings(self):
        md = self.docs / "guide.md"
        md.write_text(
            "# Payment\n"
            + ("Invoices are issued on the first day of every month. " * 20)
            + "\n## Late fees\n"
            + "Late fee is 25 dollars after thirty days.\n",
            encoding="utf-8",
        )
        pieces = read_document(md)
        sections = split_into_sections(pieces, target_chars=300)
        locs = [loc for _, loc in sections]
        self.assertTrue(any(loc == "Payment" for loc in locs))
        self.assertTrue(any(loc == "Payment > Late fees" for loc in locs))
        for text, loc in sections:
            if loc == "Payment":
                self.assertNotIn("25 dollars", text)
            if loc == "Payment > Late fees":
                self.assertNotIn("first day", text)

    def test_txt_line_ranges_and_cp1252_decode(self):
        txt = self.docs / "notes.txt"
        raw = b"Line with smart dash \x97 and content.\n" * 40
        txt.write_bytes(raw)
        pieces = read_document(txt)
        sections = split_into_sections(pieces, target_chars=250)
        self.assertGreater(len(sections), 1)
        self.assertTrue(sections[0][1].startswith("lines "))
        self.assertIn("\u2014", sections[0][0])

    def test_unsupported_legacy_empty_and_damaged_files(self):
        for ext, hint in ((".doc", ".docx"), (".xls", ".xlsx")):
            p = self.docs / f"old{ext}"
            p.write_bytes(b"fake")
            with self.assertRaisesRegex(ReaderError, hint):
                read_document(p)
        empty = self.docs / "empty.txt"
        empty.write_text("   \n\n  ", encoding="utf-8")
        with self.assertRaisesRegex(ReaderError, "empty"):
            read_document(empty)
        bad_pdf = self.docs / "broken.pdf"
        bad_pdf.write_bytes(b"not a real pdf at all")
        with self.assertRaisesRegex(ReaderError, "Could not read PDF"):
            read_document(bad_pdf)
        with self.assertRaisesRegex(ReaderError, "does not exist"):
            read_document(self.docs / "missing.txt")
        self.assertEqual(
            set(supported_extensions()),
            {".csv", ".docx", ".md", ".pdf", ".txt", ".xlsx"},
        )

    def test_docx_preserves_heading_paths_and_table_rows(self):
        from docx import Document

        path = self.docs / "terms.docx"
        document = Document()
        document.add_heading("Payment", level=1)
        document.add_heading("Late fees", level=2)
        document.add_paragraph("Fees start after the grace period.")
        table = document.add_table(rows=2, cols=2)
        table.cell(0, 0).text = "Method"
        table.cell(0, 1).text = "Fee"
        table.cell(1, 0).text = "Wire transfer"
        table.cell(1, 1).text = "25 dollars"
        document.save(path)

        pieces = read_document(path)
        sections = split_into_sections(pieces, target_chars=120)
        self.assertTrue(any(location == "Payment > Late fees" for _, location in sections))
        self.assertTrue(
            any("25 dollars" in text and "Table 1, row 2" in location
                for text, location in sections)
        )
        self.assertFalse(any("Fees start" in text and location == "Payment" for text, location in sections))

    def test_csv_and_xlsx_repeat_column_names_and_identify_sheet_rows(self):
        import openpyxl

        csv_path = self.docs / "ledger.csv"
        csv_path.write_text(
            "Person,Amount\nAda,12\nBea,18\n",
            encoding="utf-8",
        )
        csv_pieces = read_document(csv_path)
        self.assertTrue(any(location.startswith("Sheet1, rows 2-") for _, location in csv_pieces))
        self.assertIn("Person: Ada", csv_pieces[0][0])
        self.assertIn("Amount: 12", csv_pieces[0][0])
        card = build_basic_card(csv_path.name, csv_pieces)
        self.assertIn("cannot add them up", format_card_text(card))

        book_path = self.docs / "ledger.xlsx"
        workbook = openpyxl.Workbook()
        first = workbook.active
        first.title = "Invoices"
        first.append(["Customer", "Balance"])
        first.append(["Ada", 120])
        first.append(["Bea", 180])
        second = workbook.create_sheet("Credits")
        second.append(["Customer", "Credit"])
        second.append(["Lin", 30])
        workbook.save(book_path)
        workbook.close()

        xlsx_pieces = read_document(book_path)
        self.assertTrue(any(location.startswith("Invoices, rows 2-") for _, location in xlsx_pieces))
        self.assertTrue(any(location.startswith("Credits, rows 2-") for _, location in xlsx_pieces))
        self.assertIn("Customer: Ada", xlsx_pieces[0][0])
        self.assertIn("Balance: 120", xlsx_pieces[0][0])
        self.assertIn("cannot add them up", format_card_text(build_basic_card(book_path.name, xlsx_pieces)))

    def test_docx_xlsx_and_csv_report_damaged_or_empty_content(self):
        damaged_docx = self.docs / "damaged.docx"
        damaged_docx.write_bytes(b"not a zip file")
        with self.assertRaisesRegex(ReaderError, "Could not read Word document"):
            read_document(damaged_docx)

        damaged_book = self.docs / "damaged.xlsx"
        damaged_book.write_bytes(b"not a workbook")
        with self.assertRaisesRegex(ReaderError, "Could not read Excel workbook"):
            read_document(damaged_book)

        empty_csv = self.docs / "empty.csv"
        empty_csv.write_text("", encoding="utf-8")
        with self.assertRaisesRegex(ReaderError, "empty"):
            read_document(empty_csv)

        empty_book = self.docs / "empty.xlsx"
        import openpyxl
        workbook = openpyxl.Workbook()
        workbook.save(empty_book)
        workbook.close()
        with self.assertRaisesRegex(ReaderError, "No data rows"):
            read_document(empty_book)

        empty_pdf = make_pdf(self.docs / "no-pages.pdf", [])
        with self.assertRaisesRegex(ReaderError, "contains no pages"):
            read_document(empty_pdf)

    def test_password_protected_pdf_has_clear_error(self):
        from pypdf import PdfReader, PdfWriter

        source = make_pdf(self.docs / "plain.pdf", ["Private text"])
        reader = PdfReader(str(source))
        writer = PdfWriter()
        writer.append(reader)
        writer.encrypt("secret")
        protected = self.docs / "protected.pdf"
        with protected.open("wb") as stream:
            writer.write(stream)

        with self.assertRaisesRegex(ReaderError, "Password-protected PDF"):
            read_document(protected)


class ScannedPdfTests(FilesCase):
    def test_stage1_scanned_pdf_is_attachable_and_does_not_load_ocr(self):
        scanned = make_image_pdf(self.docs / "scanned.pdf", "invoice amount is 42 dollars")
        fm = self.make_files(auto_start=False)
        with patch("prism.files._load_ocr_engine", side_effect=AssertionError("stage 1 must not load OCR")):
            record, created = fm.upload(scanned, chat_id="chat1", start_worker=False)

        self.assertTrue(created)
        self.assertEqual(record.status, "pending")
        self.assertEqual(record.ocr_pages, (1,))
        self.assertEqual(record.ocr_pages_total, 1)
        self.assertEqual(record.ocr_pages_done, 0)
        self.assertEqual(record.total_sections, 0)
        self.assertEqual(fm.list_files(chat_id="chat1")[0].file_id, record.file_id)
        self.assertIn("OCR pages 0/1", Chat._status_label(record))

    def test_ocr_processes_only_textless_pages_and_indexes_page_label(self):
        searchable = make_pdf(self.docs / "text.pdf", ["Existing text page: policy is active."])
        scanned = make_image_pdf(self.docs / "image.pdf", "invoice amount is 42 dollars")
        combined = merge_pdfs([searchable, scanned], self.docs / "mixed.pdf")
        fm = self.make_files(config=FilesConfig(min_score=0.05))
        record, _ = fm.upload(combined, chat_id="chat1", start_worker=True)

        self.assertEqual(record.ocr_pages, (2,))
        self.assertEqual(record.ocr_pages_total, 1)
        self.assertTrue(fm.wait_idle(timeout=30))
        indexed = fm.library.get_file(record.file_id)
        self.assertEqual(indexed.status, "ready")
        self.assertEqual(indexed.ocr_pages_done, 1)
        sections = fm.library.get_sections(record.file_id)
        self.assertTrue(any(section.location == "page 1" for section in sections))
        scanned_sections = [section for section in sections if section.location == "page 2 (scanned)"]
        self.assertTrue(scanned_sections)
        self.assertIn("42 dollars", " ".join(section.text.lower() for section in scanned_sections))

    def test_ocr_progress_is_persisted_and_resumes_after_interruption(self):
        first_image = make_image_pdf(self.docs / "page1.pdf", "page one")
        second_image = make_image_pdf(self.docs / "page2.pdf", "page two")
        combined = merge_pdfs([first_image, second_image], self.docs / "two-scans.pdf")
        config = FilesConfig(embed_batch_size=1)
        first = self.make_files(config=config)
        record, _ = first.upload(combined, chat_id="chat1", start_worker=False)
        first_page_started = threading.Event()
        release_first_page = threading.Event()
        page_calls = []

        def fake_ocr_page(pdf, page_number, engine):
            page_calls.append(page_number)
            if page_number == 1:
                first_page_started.set()
                if not release_first_page.wait(timeout=5):
                    raise TimeoutError("test did not release OCR page one")
            return f"scanned page {page_number} has a searchable marker"

        with (
            patch("prism.files._load_ocr_engine", return_value=lambda image: None),
            patch("prism.files._ocr_page_text", side_effect=fake_ocr_page),
        ):
            worker = first.start_worker(requeue_pending=False)
            worker.enqueue(record.file_id)
            self.assertTrue(first_page_started.wait(timeout=5))
            first.stop_worker(timeout=0)
            release_first_page.set()
            worker._thread.join(timeout=5)

        interrupted = first.library.get_file(record.file_id)
        self.assertEqual(interrupted.status, "embedding")
        self.assertEqual(interrupted.ocr_pages_done, 1)
        self.assertEqual(interrupted.ocr_pages, (2,))
        self.assertEqual(interrupted.total_sections, 1)
        first.close()

        second = self.make_files(config=config)
        with (
            patch("prism.files._load_ocr_engine", return_value=lambda image: None),
            patch(
                "prism.files._ocr_page_text",
                side_effect=lambda pdf, page_number, engine: (
                    page_calls.append(page_number)
                    or f"scanned page {page_number} has a searchable marker"
                ),
            ),
        ):
            resumed_worker = second.start_worker(requeue_pending=True)
            self.assertTrue(resumed_worker.wait_idle(timeout=10))

        finished = second.library.get_file(record.file_id)
        self.assertEqual(finished.status, "ready")
        self.assertEqual(finished.ocr_pages_done, 2)
        self.assertEqual(finished.ocr_pages, ())
        self.assertEqual(finished.embedded_sections, 2)
        self.assertEqual(page_calls, [1, 2])
        self.assertEqual(len(second.library.get_sections(record.file_id)), 2)


class AcceptanceCriteriaTests(FilesCase):
    def test_ac01_deep_pdf_fact_reaches_prompt_with_page_label(self):
        pages = [f"Filler weather calm river walk page number {i}." for i in range(1, 26)]
        pages[20] = "The secret vault unlock passphrase is saffron_compass_94."
        pdf = make_pdf(self.docs / "handbook.pdf", pages)

        fm = self.make_files(config=FilesConfig(min_score=0.10))
        rec, created = fm.upload(pdf, chat_id="chat1", start_worker=True)
        self.assertTrue(created)
        self.assertTrue(fm.wait_idle(timeout=10))
        self.assertEqual(fm.library.get_file(rec.file_id).status, "ready")

        mgr = self.make_manager(fm, "chat1")
        prompt = self.say(mgr, "secret vault unlock passphrase")
        self.assertEqual(prompt[-1].content, "secret vault unlock passphrase")
        self.assertGreaterEqual(len(prompt), 2)
        injected = prompt[-2].content
        self.assertIn("saffron_compass_94", injected)
        self.assertIn("handbook.pdf (page 21)", injected)
        self.assertIn(REFERENCE_HEADER, injected)

    def test_ac02_prompt_never_exceeds_l1_budget_or_35_percent(self):
        txt = self.docs / "big.txt"
        body = "\n\n".join(
            f"Section {i}: alpha beta gamma delta keyword match detail {i} " + ("lorem ipsum " * 30)
            for i in range(6)
        )
        txt.write_text(body, encoding="utf-8")

        fm = self.make_files(config=FilesConfig(min_score=0.05, max_sections=4, budget_fraction=0.35))
        fm.upload(txt, chat_id="chat1", start_worker=True)
        self.assertTrue(fm.wait_idle(timeout=10))

        # Scenario A: tight reply_reserve + substantial L1 conversation (protect_recent_pages=1 lets L1 honor reserve)
        mgr = self.make_manager(fm, "chat1", max_tokens=1000, reply_reserve=250, protect_recent_pages=1)
        self.say(mgr, "filler " * 300, "reply " * 200)
        prompt = self.say(mgr, "alpha beta gamma delta keyword match")
        total_tokens = sum(m.tokens for m in prompt)
        self.assertLessEqual(total_tokens + 250, 1000)
        self.assertIsNotNone(mgr.last_selection.prompt_message)
        self.assertGreater(mgr.last_selection.tokens, 0)
        self.assertLessEqual(mgr.last_selection.tokens, int(1000 * 0.35))

        # Scenario A2: older pages may be demoted to preserve the hard reply reserve.
        mgr_full = self.make_manager(fm, "chat1full", max_tokens=1000, reply_reserve=250, protect_recent_pages=2)
        fm.attach(txt.name, "chat1full")
        self.say(mgr_full, "filler " * 300, "reply " * 200)
        prompt_full = self.say(mgr_full, "alpha beta gamma delta keyword match")
        self.assertLessEqual(sum(m.tokens for m in prompt_full) + 250, 1000)
        self.assertLessEqual(mgr_full.last_selection.tokens, int(1000 * 0.35))

        # Scenario B: plenty of free room — 35% cap still enforced strictly
        mgr2 = self.make_manager(fm, "chat1b", max_tokens=600, reply_reserve=50)
        fm.attach(txt.name, "chat1b")
        prompt2 = self.say(mgr2, "alpha beta gamma delta keyword match")
        self.assertLessEqual(sum(m.tokens for m in prompt2) + 50, 600)
        self.assertIsNotNone(mgr2.last_selection.prompt_message)
        self.assertGreater(mgr2.last_selection.tokens, 0)
        self.assertLessEqual(mgr2.last_selection.tokens, int(600 * 0.35))

    def test_reply_reserve_survives_wanted_page_promotion(self):
        fm = self.make_files(embedder=None)
        mgr = self.make_manager(
            fm,
            max_tokens=100,
            reply_reserve=20,
            protect_recent_pages=1,
            decisions={1: "new", 2: "new", 3: "new", 4: "continue"},
            scores={4: {1: 0.9}},
        )
        self.say(mgr, "a" * 80, "b" * 40)
        self.say(mgr, "c" * 80, "d" * 40)
        self.say(mgr, "e" * 80, "f" * 40)

        mgr.move(0, mgr.l1, mgr.l2)
        mgr.drain_events()

        self.say(mgr, "g" * 20)
        self.assertEqual(mgr.l1.seqs(), [0, 2])
        self.assertEqual([page.seq for page in mgr.l2.pages()], [1])
        self.assertEqual(mgr.page_table.where(0), "L1")
        self.assertEqual(mgr.page_table.where(1), "L2")
        self.assertEqual(mgr.page_table.where(2), "L1")
        self.assertEqual(set(mgr.page_table.pages_in("L1")), set(mgr.l1.seqs()))
        self.assertEqual(
            set(mgr.page_table.pages_in("L2")),
            {page.seq for page in mgr.l2.pages()},
        )
        self.assertGreaterEqual(mgr.l1.max_tokens - mgr.l1.used_tokens, 20)
        self.assertEqual(
            mgr.drain_events(),
            ["move page 1: L1 -> L2", "move page 0: L2 -> L1"],
        )

    def test_no_l4_differential_reserve_matches_main(self):
        for reserve, text, should_raise in (
            (0, "x" * 400, False),
            (20, "x" * 400, False),
            (100, "x" * 400, False),
            (100, "x" * 404, True),
        ):
            mgr = self.make_manager(
                None,
                max_tokens=100,
                reply_reserve=reserve,
                with_store=False,
            )
            # make_manager currently expects fm; allow None for this differential.
            if should_raise:
                with self.assertRaises(L1FullError):
                    mgr.prepare_context(text)
            else:
                prompt = mgr.prepare_context(text)
                self.assertEqual(prompt[-1].content, text)
                self.assertLessEqual(
                    sum(m.tokens for m in prompt),
                    100,
                )

    def test_final_prompt_check_drops_injected_blocks_before_overflow(self):
        md = self.docs / "overflow.md"
        md.write_text("# Overflow\n" + ("document evidence " * 100), encoding="utf-8")
        fm = self.make_files(config=FilesConfig(min_score=0.05))
        rec, _ = fm.upload(md, chat_id="chat1", start_worker=True)
        self.assertTrue(fm.wait_idle(timeout=10))
        mgr = self.make_manager(
            fm,
            "chat1",
            max_tokens=200,
            reply_reserve=80,
            protect_recent_pages=1,
        )
        mgr.prepare_context("filler " * 50)
        prompt = mgr.prepare_context("overflow.md document evidence")
        self.assertLessEqual(
            sum(m.tokens for m in prompt) + mgr.reply_reserve,
            mgr.l1.max_tokens,
        )

    def test_user_message_and_reply_reserve_must_fit_l1(self):
        fm = self.make_files(embedder=None)
        mgr = self.make_manager(
            fm,
            max_tokens=100,
            reply_reserve=80,
            with_store=False,
        )

        with self.assertRaises(L1FullError):
            mgr.prepare_context("x" * 100)

        self.assertEqual(mgr.l1.seqs(), [])
        self.assertEqual(mgr.topics.all(), [])

    def test_bring_in_needed_stops_after_first_block_and_logs_one_summary(self):
        fm = self.make_files(embedder=None)
        mgr = self.make_manager(
            fm, max_tokens=1000, protect_recent_pages=1, with_store=False
        )
        self.say(mgr, "x" * 4000)
        topic_id = mgr.open_topic_id
        self.assertIsNotNone(topic_id)

        for seq in range(1, 76):
            page = PageBlock(
                seq=seq,
                topic_id=topic_id,
                data=[Message("user", f"old page {seq}")],
                is_open=False,
            )
            mgr.l2.put(page)
            mgr.topics.add_page(topic_id, seq)
            mgr.page_table.set(seq, "L2")
        mgr._next_seq = 76
        mgr._last_needed = list(range(75, 0, -1))
        mgr.drain_events()

        def allocations():
            return (
                [(p.seq, p.tokens, p.is_open) for p in mgr.l1.pages()],
                [(p.seq, p.tokens, p.is_open) for p in mgr.l2.pages()],
                {seq: mgr.page_table.where(seq) for seq in range(76)},
            )

        before = allocations()
        with patch.object(mgr, "_make_room", wraps=mgr._make_room) as make_room:
            mgr._bring_in_needed({topic_id: 1.0})
        events = mgr.drain_events()
        self.assertEqual(make_room.call_count, 1)
        self.assertEqual(len(events), 1)
        self.assertIn("no room for remaining wanted pages", events[0])
        self.assertEqual(allocations(), before)

    def test_ac03_l1_pages_unchanged_and_no_file_text_in_storage(self):
        secret = "UNIQUE_FILE_EXCERPT_ORCHID_7721"
        md = self.docs / "orchid.md"
        md.write_text(f"# Botany\n{secret} grows in mountain mist.\n", encoding="utf-8")

        fm = self.make_files(config=FilesConfig(min_score=0.05))
        fm.upload(md, chat_id="chat1", start_worker=True)
        self.assertTrue(fm.wait_idle(timeout=10))

        mgr = self.make_manager(fm, "chat1", with_l3=True, decisions={1: "new", 2: "new"})
        self.say(mgr, "hello world", "hi there")
        before_seqs = mgr.l1.seqs()

        original_select = fm.select_for_turn

        def assert_selection_is_read_only(*args, **kwargs):
            def snapshot():
                return (
                    [
                        (p.seq, p.topic_id, p.is_open, [(m.role, m.content) for m in p.data])
                        for p in mgr.l1.pages()
                    ],
                    [
                        (p.seq, p.topic_id, p.is_open, [(m.role, m.content) for m in p.data])
                        for p in mgr.l2.pages()
                    ],
                    mgr.store._db.execute(
                        "SELECT seq, topic_id, type, messages_json, is_open FROM pages ORDER BY seq"
                    ).fetchall(),
                    mgr.l3._collection.get(include=["documents"])["documents"],
                )

            before = snapshot()
            selection = original_select(*args, **kwargs)
            self.assertEqual(snapshot(), before)
            return selection

        with patch.object(fm, "select_for_turn", side_effect=assert_selection_is_read_only):
            prompt = self.say(mgr, "orchid mountain mist")
        self.assertTrue(any(secret in m.content for m in prompt), "file excerpt reached prompt")
        # L1 pages hold ONLY conversation messages, never the injected file text
        l1_text = "\n".join(m.content for p in mgr.l1.pages() for m in p.data)
        l2_text = "\n".join(m.content for p in mgr.l2.pages() for m in p.data)
        self.assertNotIn(secret, l1_text)
        self.assertNotIn(secret, l2_text)
        self.assertNotIn(REFERENCE_HEADER, l1_text)
        # Same conversation pages (only the new topic page 1 opened, matching normal turn without files)
        self.assertEqual(mgr.l1.seqs(), before_seqs + [1])
        # SQLite pages table has zero file text
        pages, _, _ = mgr.store.load()
        db_text = "\n".join(m.content for p in pages for m in p.data)
        self.assertNotIn(secret, db_text)
        # L3 has zero file text
        l3_docs = mgr.l3._collection.get(include=["documents"])["documents"]
        self.assertFalse(any(secret in d for d in l3_docs))
        # Next turn on a new topic without matching words does NOT carry the excerpt
        prompt2 = self.say(mgr, "quantum mechanics lecture notes on relativity and particles")
        self.assertFalse(any(secret in m.content for m in prompt2))

    def test_ac04_unattached_file_never_appears(self):
        md = self.docs / "private_a.md"
        md.write_text("# Secret\nThe submarine launch code is cobalt_falcon.\n", encoding="utf-8")

        fm = self.make_files(config=FilesConfig(min_score=0.05))
        fm.upload(md, chat_id="chat_a", start_worker=True)
        self.assertTrue(fm.wait_idle(timeout=10))

        mgr_b = self.make_manager(fm, "chat_b")
        prompt_b = self.say(mgr_b, "submarine launch code cobalt_falcon")
        self.assertEqual(len(prompt_b), 1, "no file block injected for unattached chat")
        self.assertFalse(any("cobalt_falcon" in m.content for m in prompt_b[:-1]))
        self.assertFalse(any(REFERENCE_HEADER in m.content for m in prompt_b))

    def test_ac05_dedupe_identical_content_stores_once(self):
        p1 = self.docs / "first.txt"
        p2 = self.docs / "copy.txt"
        content = "Duplicate detection test content about emerald lighthouse.\n"
        p1.write_text(content, encoding="utf-8")
        p2.write_text(content, encoding="utf-8")

        fm = self.make_files()
        r1, c1 = fm.upload(p1, chat_id="chat1", start_worker=False)
        self.assertTrue(c1)

        # Same path, unchanged (size, mtime_ns) -> stat cache hit, sha256_file NOT called
        with patch("prism.files.sha256_file", side_effect=AssertionError("should hit stat cache")):
            r1_again, c1_again = fm.upload(p1, chat_id="chat2", start_worker=False)
        self.assertFalse(c1_again)
        self.assertEqual(r1_again.file_id, r1.file_id)

        # Different path, identical bytes -> streamed hash matches, stored once
        r2, c2 = fm.upload(p2, chat_id="chat3", start_worker=False)
        self.assertFalse(c2)
        self.assertEqual(r2.file_id, r1.file_id)

        self.assertEqual(len(fm.library.list_files()), 1)
        self.assertEqual(len(fm.library.get_sections(r1.file_id)), 1)
        self.assertEqual(fm.library.chats_using(r1.file_id), ["chat1", "chat2", "chat3"])

    def test_reupload_changed_same_path_replaces_chat_attachment(self):
        path = self.docs / "replacement.txt"
        path.write_text("OLD_REPLACEMENT_CONTENT", encoding="utf-8")
        fm = self.make_files(embedder=None)
        old, created = fm.upload(path, chat_id="chat1", start_worker=False)
        self.assertTrue(created)

        path.write_text("NEW_REPLACEMENT_CONTENT_WITH_DIFFERENT_LENGTH", encoding="utf-8")
        new, created = fm.upload(path, chat_id="chat1", start_worker=False)

        self.assertTrue(created)
        self.assertNotEqual(old.file_id, new.file_id)
        attached = fm.list_files(chat_id="chat1")
        self.assertEqual([record.file_id for record in attached], [new.file_id])

    def test_ac06_stage1_never_calls_embedder_and_is_attachable(self):
        calls = []

        def exploding_embedder(texts):
            calls.append(list(texts))
            raise AssertionError("embedder must NOT be called during Stage 1 upload")

        pdf = make_pdf(self.docs / "spec.pdf", ["Page one architecture notes.", "Page two API design."])
        fm = self.make_files(embedder=exploding_embedder, auto_start=False)
        rec, created = fm.upload(pdf, chat_id="chat1", start_worker=False)
        self.assertTrue(created)
        self.assertEqual(calls, [])
        self.assertEqual(rec.status, "pending")
        self.assertEqual(rec.embedded_sections, 0)
        self.assertEqual(rec.total_sections, 2)

        # Immediately attachable to another chat without embedding
        attached = fm.attach("spec.pdf", "chat2")
        self.assertEqual(attached.file_id, rec.file_id)
        self.assertEqual(len(fm.list_files(chat_id="chat2")), 1)
        self.assertEqual(calls, [])

    def test_ac07_interrupt_worker_preserves_progress_and_resumes(self):
        pages = [f"Unique topic keyword_{i} content details on page {i}." for i in range(1, 7)]
        pdf = make_pdf(self.docs / "long.pdf", pages)

        holder: dict[str, FileManager] = {}
        resumed_texts: list[str] = []

        class ResumableEmbedder:
            def __init__(self, *, interrupt=False):
                self.interrupt = interrupt
                self.calls = 0

            def __call__(self, texts):
                self.calls += 1
                if not self.interrupt:
                    resumed_texts.extend(texts)
                if self.interrupt and self.calls == 1:
                    # The first batch commits; the next batch does not run.
                    holder["fm"].stop_worker(timeout=0)
                return words_embedder(texts)

        cfg = FilesConfig(embed_batch_size=2, min_score=0.05)
        fm1 = self.make_files(embedder=ResumableEmbedder(interrupt=True), config=cfg, auto_start=False)
        holder["fm"] = fm1
        rec, _ = fm1.upload(pdf, chat_id="chat1", start_worker=True)
        fm1._worker._thread.join(timeout=5)

        mid = fm1.library.get_file(rec.file_id)
        self.assertEqual(mid.status, "embedding")
        self.assertEqual(mid.embedded_sections, 2)
        self.assertEqual(mid.total_sections, 6)
        self.assertEqual(len(fm1.library.get_sections(rec.file_id)), 6, "no sections deleted on interrupt")
        self.assertEqual(fm1.index.count(), 2)
        fm1.close()

        # Restart with a fresh FileManager + worker against the same library.db and Chroma
        fm2 = self.make_files(embedder=ResumableEmbedder(), config=cfg, auto_start=True)
        self.assertTrue(fm2.wait_idle(timeout=10))
        done = fm2.library.get_file(rec.file_id)
        self.assertEqual(done.status, "ready")
        self.assertEqual(done.embedded_sections, 6)
        self.assertEqual(len(resumed_texts), 4, "resumed strictly from embedded_sections=2")
        self.assertEqual(fm2.index.count(), 6)

    def test_worker_fetches_sections_one_batch_at_a_time(self):
        pdf = make_pdf(
            self.docs / "batching.pdf",
            [f"Batch test page {i} contains distinct section text." for i in range(5)],
        )
        fm = self.make_files(config=FilesConfig(embed_batch_size=2))
        calls = []
        original_get_sections = LibraryStore.get_sections

        def tracked_get_sections(store, file_id, start=0, limit=None):
            calls.append((start, limit, threading.current_thread().name))
            return original_get_sections(store, file_id, start=start, limit=limit)

        with patch.object(LibraryStore, "get_sections", tracked_get_sections):
            record, _ = fm.upload(pdf, chat_id="chat1", start_worker=True)
            self.assertTrue(fm.wait_idle(timeout=10))

        self.assertEqual(record.total_sections, 5)
        self.assertEqual(
            [(start, limit) for start, limit, _ in calls],
            [(0, 2), (2, 2), (4, 2)],
        )
        self.assertTrue(all(name == "prism-l4-embed-worker" for _, _, name in calls))

    def test_forget_during_gated_embed_does_not_reinsert_chroma(self):
        md = self.docs / "forget-race.md"
        md.write_text("# Race\nForget race section text.\n", encoding="utf-8")
        started = threading.Event()
        release = threading.Event()

        def gated(texts):
            started.set()
            if not release.wait(timeout=5):
                raise TimeoutError("embedder release timeout")
            return words_embedder(texts)

        fm = self.make_files(embedder=gated, auto_start=False)
        rec, _ = fm.upload(md, chat_id="race-chat", start_worker=True)
        self.assertTrue(started.wait(timeout=5))
        fm.forget(rec.file_id)
        release.set()
        fm.wait_idle(timeout=10)

        self.assertIsNone(fm.library.get_file(rec.file_id))
        self.assertEqual(fm.library.get_sections(rec.file_id), [])
        self.assertEqual(fm.index.count(), 0)

    def test_ac08_failing_embedder_marks_failed_without_crashing(self):
        def broken_embedder(texts):
            raise RuntimeError("local model crashed")

        md = self.docs / "fail.md"
        md.write_text("# Fail\nSome important paragraph that stays safe in SQLite.\n", encoding="utf-8")

        fm = self.make_files(embedder=broken_embedder, auto_start=False)
        rec, _ = fm.upload(md, chat_id="chat1", start_worker=True)
        self.assertTrue(fm.wait_idle(timeout=10))

        after = fm.library.get_file(rec.file_id)
        self.assertEqual(after.status, "failed")
        self.assertIn("local model crashed", after.error or "")
        self.assertEqual(len(fm.library.get_sections(rec.file_id)), 1, "sections preserved in SQLite")

        # Chat does not crash and reports failure note
        mgr = self.make_manager(fm, "chat1")
        prompt = self.say(mgr, "important paragraph")
        self.assertEqual(prompt[-1].content, "important paragraph")
        self.assertTrue(any("indexing failed" in n for n in mgr.last_file_notes))

    def test_failed_file_retry_command_startup_and_three_attempt_limit(self):
        md = self.docs / "retry.md"
        md.write_text("# Retry\nThis document always fails embedding.\n", encoding="utf-8")
        embed_calls = []

        def broken_embedder(texts):
            embed_calls.append(list(texts))
            raise RuntimeError("retry test failure")

        config = FilesConfig(embed_batch_size=1)
        first = self.make_files(embedder=broken_embedder, config=config)
        record, _ = first.upload(md, chat_id="chat1", start_worker=True)
        self.assertTrue(first.wait_idle(timeout=10))
        self.assertEqual(first.library.get_file(record.file_id).embed_attempts, 1)

        def build(store, l3, files=None):
            return ContextManager(
                l1=L1(500),
                l2=L2(),
                topics=TopicTable(),
                page_table=PageTable(),
                segmenter=KeywordSegmenter(),
                router=KeywordRouter(),
                card_writer=FakeCardWriter(),
                l3=l3,
                store=store,
                files=files,
            )

        sessions = SessionManager(build, self.dir, use_l3=False, files=first)
        self.addCleanup(sessions.close)
        sessions.create("Retry")
        chat = Chat(sessions)
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            chat.command("/retry retry.md")
        self.assertIn("Retry queued: retry.md", output.getvalue())
        self.assertTrue(first.wait_idle(timeout=10))
        self.assertEqual(first.library.get_file(record.file_id).embed_attempts, 2)

        sessions.close()
        first.close()
        second = self.make_files(embedder=broken_embedder, config=config, auto_start=True)
        self.assertTrue(second.wait_idle(timeout=10))
        self.assertEqual(second.library.get_file(record.file_id).embed_attempts, 3)
        self.assertEqual(len(embed_calls), 3)
        with self.assertRaises(FileRetryError):
            second.retry("retry.md")

        second.close()
        third = self.make_files(embedder=broken_embedder, config=config, auto_start=True)
        self.assertTrue(third.wait_idle(timeout=10))
        final = third.library.get_file(record.file_id)
        self.assertEqual(final.status, "failed")
        self.assertEqual(final.embed_attempts, 3)
        self.assertEqual(len(embed_calls), 3)

    def test_ac09_partial_embedding_is_searchable_and_reports_progress(self):
        pages = [
            "Intro overview document alpha.",
            "Beacon calibration frequency is 433_megahertz.",
            "Unindexed page three gamma.",
            "Unindexed page four delta.",
            "Unindexed page five zebra_hidden.",
        ]
        pdf = make_pdf(self.docs / "partial.pdf", pages)
        cfg = FilesConfig(embed_batch_size=2, min_score=0.05)
        fm = self.make_files(config=cfg, auto_start=False)
        rec, _ = fm.upload(pdf, chat_id="chat1", start_worker=False)

        # Manually embed ONLY the first 2 sections, leaving status='embedding' (2/5)
        first_two = fm.library.get_sections(rec.file_id, start=0, limit=2)
        embedded_ids = {section.section_id for section in first_two}
        embs = words_embedder([s.text for s in first_two])
        fm.index.upsert_sections(
            ids=[s.section_id for s in first_two],
            documents=[s.text for s in first_two],
            metadatas=[
                {"file_id": s.file_id, "section_id": s.section_id, "position": s.position, "location": s.location}
                for s in first_two
            ],
            embeddings=embs,
        )
        fm.library.update_status(rec.file_id, "embedding", embedded_sections=2, error=None)

        mgr = self.make_manager(fm, "chat1")
        prompt = self.say(mgr, "beacon calibration frequency")
        self.assertTrue(any("433_megahertz" in m.content for m in prompt))
        self.assertTrue(any("indexed 2/5 sections" in n for n in mgr.last_file_notes))

        # Section 4 is not embedded yet so it does not appear in any injected block
        prompt2 = self.say(mgr, "zebra_hidden")
        self.assertFalse(any("zebra_hidden" in m.content for m in prompt2[:-1]))
        self.assertTrue(
            all(section.section_id in embedded_ids for section in mgr.last_selection.sections)
        )
        self.assertTrue(any("indexed 2/5 sections" in n for n in mgr.last_file_notes))

    def test_ac10_existing_chat_db_opens_unchanged(self):
        legacy_path = self.dir / "chat-oldchat.db"
        conn = sqlite3.connect(legacy_path)
        conn.executescript(
            """
            CREATE TABLE pages (
                seq INTEGER PRIMARY KEY, topic_id INTEGER NOT NULL, type TEXT NOT NULL,
                messages_json TEXT NOT NULL, is_open INTEGER NOT NULL);
            CREATE TABLE topics (
                id INTEGER PRIMARY KEY, card_json TEXT NOT NULL, page_seqs_json TEXT NOT NULL, is_open INTEGER NOT NULL);
            CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);
            PRAGMA user_version = 1;
            """
        )
        conn.execute(
            "INSERT INTO pages VALUES (0, 1, 'chat', ?, 1)",
            (json.dumps([["user", "hello old world"]]),),
        )
        conn.execute(
            "INSERT INTO topics VALUES (1, ?, ?, 1)",
            (json.dumps({"label": "Old", "description": "", "key_facts": [], "entities": [], "covered_through": -1}),
             json.dumps([0])),
        )
        conn.execute("INSERT INTO meta VALUES ('next_seq', '1')")
        conn.execute("INSERT INTO meta VALUES ('next_topic_id', '2')")
        conn.execute("INSERT INTO meta VALUES ('open_seq', '0')")
        conn.commit()
        conn.close()

        with Store("oldchat", self.dir) as store:
            pages, topics, meta = store.load()
            self.assertEqual(pages[0].data[0].content, "hello old world")
            self.assertEqual(topics[0].card.label, "Old")
            self.assertEqual(meta["next_seq"], 1)
            version = store._db.execute("PRAGMA user_version").fetchone()[0]
            self.assertEqual(version, 1)
            tables = {
                r[0] for r in store._db.execute("SELECT name FROM sqlite_master WHERE type='table'")
            }
            self.assertIn("topic_files", tables)
            self.assertIn("pastes", tables)

    def test_existing_library_db_gets_retry_counter(self):
        path = self.dir / "legacy-library.db"
        db = sqlite3.connect(path)
        db.execute(
            """
            CREATE TABLE files (
                file_id TEXT PRIMARY KEY, name TEXT NOT NULL, file_type TEXT NOT NULL,
                size INTEGER NOT NULL, mtime_ns INTEGER NOT NULL, source_path TEXT,
                card_json TEXT NOT NULL, status TEXT NOT NULL,
                embedded_sections INTEGER NOT NULL DEFAULT 0,
                total_sections INTEGER NOT NULL DEFAULT 0, error TEXT, created_at TEXT NOT NULL
            )
            """
        )
        db.execute(
            """
            INSERT INTO files (
                file_id, name, file_type, size, mtime_ns, card_json, status, created_at
            ) VALUES ('legacy-id', 'legacy.md', '.md', 12, 1, '{}', 'failed', 'now')
            """
        )
        db.commit()
        db.close()

        with LibraryStore(path) as library:
            record = library.get_file("legacy-id")
            self.assertEqual(record.embed_attempts, 0)
            self.assertIn(
                "embed_attempts",
                {row["name"] for row in library._db.execute("PRAGMA table_info(files)")},
            )
            self.assertIn(
                "embedding_model",
                {row["name"] for row in library._db.execute("PRAGMA table_info(files)")},
            )
            migrated = {row["name"] for row in library._db.execute("PRAGMA table_info(files)")}
            self.assertTrue(
                {"ocr_pages_json", "ocr_pages_total", "ocr_pages_done"}.issubset(migrated)
            )

    def test_ac11_regression_topic_change_and_the_login_file(self):
        # Bug (b): phrases like "the login file" must NOT be treated as "this file"
        for phrase in ("the login file", "the config file", "the auth document", "a file about login"):
            self.assertFalse(mentions_this_file(phrase), phrase)
        for phrase in ("summarize this file", "what is in that document", "check the attached PDF"):
            self.assertTrue(mentions_this_file(phrase), phrase)

        md = self.docs / "violin_notes.md"
        md.write_text("# Strings\nViolin strings should be tuned to G D A E.\n", encoding="utf-8")
        fm = self.make_files(config=FilesConfig(min_score=0.10))
        fm.upload(md, chat_id="chat1", start_worker=True)
        self.assertTrue(fm.wait_idle(timeout=10))

        # Turn 1: asks about violin; Turn 2: topic changes ("new") with short message "and more"
        # Must NOT borrow previous question!
        mgr = self.make_manager(fm, "chat1", decisions={1: "new", 2: "new", 3: "continue"})
        self.say(mgr, "tell me about violin strings")
        self.say(mgr, "and more")
        self.assertEqual(mgr.last_selection.query_used, "and more")
        self.assertEqual(mgr.last_selection.sections, [])

        # Bug (b) end-to-end: "the login file" must NOT fall back to violin_notes.md card
        self.say(mgr, "check the login file")
        self.assertEqual(mgr.last_selection.sections, [])

        # Explicit "this file" DOES select violin_notes.md card when words don't match a section
        self.say(mgr, "summarize this file")
        self.assertTrue(mgr.last_selection.sections)
        self.assertTrue(mgr.last_selection.sections[0].is_card)
        self.assertEqual(mgr.last_selection.sections[0].file_name, "violin_notes.md")

    def test_chat_prints_pdf_file_card_for_this_file_question(self):
        pdf = make_pdf(
            self.docs / "manual.pdf",
            ["Walnut protocol: turn the amber selector clockwise before powering on."],
        )
        fm = self.make_files(embedder=None)

        def build(store, l3, files=None):
            return ContextManager(
                l1=L1(1000), l2=L2(), topics=TopicTable(), page_table=PageTable(),
                segmenter=KeywordSegmenter(), router=KeywordRouter(),
                card_writer=FakeCardWriter(), l3=l3, store=store, files=files,
            )

        sessions = SessionManager(build, self.dir, use_l3=False, files=fm)
        self.addCleanup(sessions.close)
        sessions.create("PDF preview")
        fm.upload(pdf, chat_id=sessions.current_id, start_worker=False)
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            Chat(sessions).say("what does this file say about")

        selection = sessions.current.last_selection
        self.assertIsNotNone(selection)
        self.assertTrue(selection.sections)
        self.assertTrue(selection.sections[0].is_card)
        self.assertEqual(fm.library.find_file("manual.pdf").card["summary"], "")
        printed = output.getvalue()
        self.assertIn("> user reference:", printed)
        self.assertIn("File: manual.pdf", printed)
        self.assertIn("Walnut protocol", printed)
        self.assertIn("page 1", printed)

    def test_file_card_writer_is_optional_and_google_upload_discloses_use(self):
        md = self.docs / "privacy.md"
        md.write_text("# Retention\nRecords expire after seven years.", encoding="utf-8")

        class FakeGoogleCardWriter:
            provider_name = "Google"

            def __init__(self):
                self.cards = []

            def write(self, card):
                self.cards.append(dict(card))
                return "Records have a seven-year retention period."

        writer = FakeGoogleCardWriter()
        fm = self.make_files(embedder=None, card_writer=writer)

        def build(store, l3, files=None):
            return ContextManager(
                l1=L1(1000), l2=L2(), topics=TopicTable(), page_table=PageTable(),
                segmenter=KeywordSegmenter(), router=KeywordRouter(),
                card_writer=FakeCardWriter(), l3=l3, store=store, files=files,
            )

        sessions = SessionManager(build, self.dir, use_l3=False, files=fm)
        self.addCleanup(sessions.close)
        sessions.create("Card privacy")
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            Chat(sessions).command(f'/upload "{md}"')

        text = output.getvalue()
        self.assertIn("will be sent to Google", text)
        self.assertLess(text.index("will be sent to Google"), text.index("Uploaded:"))
        record = fm.library.find_file("privacy.md")
        self.assertEqual(record.card["summary"], "Records have a seven-year retention period.")
        self.assertEqual(writer.cards[0]["headings"], ["Retention"])
        self.assertIn("Records expire after seven years", writer.cards[0]["preview"])

    def test_reference_role_is_configurable_and_gemini_serializes_it_mid_prompt(self):
        txt = self.docs / "reference.txt"
        txt.write_text("A reference excerpt.", encoding="utf-8")
        fm = self.make_files(embedder=None)
        record, _ = fm.upload(txt, chat_id="chat1", start_worker=False)
        section = fm.library.get_sections(record.file_id)[0]
        candidate = SelectedSection(
            section_id=section.section_id,
            file_id=record.file_id,
            file_name=record.name,
            location=section.location,
            text=section.text,
            score=1.0,
        )
        _, default_message, _ = fm._fit_to_budget([record], [candidate], [], 200)
        self.assertEqual(default_message.role, "user")

        system_config = FilesConfig(reference_role="system")
        system_fm = self.make_files(embedder=None, config=system_config)
        _, system_message, _ = system_fm._fit_to_budget([record], [candidate], [], 200)
        self.assertEqual(system_message.role, "system")

        class FakeInteractions:
            request = None

            def create(self, **kwargs):
                self.request = kwargs
                return type("Response", (), {"output_text": "ok"})()

        interactions = FakeInteractions()
        client = type("Client", (), {"interactions": interactions})()
        writer = type("Writer", (), {"model": "offline-test", "_get_client": lambda self: client})()
        messages = [
            Message("assistant", "Earlier reply."),
            default_message,
            Message("user", "What does this file say?"),
        ]
        self.assertEqual(GeminiReply(writer)(messages), "ok")
        prompt = interactions.request["input"]
        self.assertLess(prompt.index("assistant: Earlier reply."), prompt.index("user: " + default_message.content))
        self.assertLess(prompt.index("user: " + default_message.content), prompt.index("user: What does this file say?"))

    def test_followup_caches_ids_and_refetches_attached_text(self):
        md = self.docs / "followup.md"
        md.write_text("# Followup\nUNIQUE_FOLLOWUP_PHRASE appears here.\n", encoding="utf-8")
        fm = self.make_files(config=FilesConfig(min_score=0.05))
        rec, _ = fm.upload(md, chat_id="chat1", start_worker=True)
        self.assertTrue(fm.wait_idle(timeout=10))
        section = fm.library.get_sections(rec.file_id)[0]

        mgr = self.make_manager(fm, "chat1", decisions={1: "new", 2: "continue"})
        first = self.say(mgr, "followup.md UNIQUE_FOLLOWUP_PHRASE", "ok")
        self.assertTrue(any("UNIQUE_FOLLOWUP_PHRASE" in m.content for m in first))

        cached = getattr(mgr, "_prev_file_selection_ids", None)
        self.assertEqual(cached, [section.section_id])

        fm.detach(rec.name, "chat1")
        followup = mgr.prepare_context("ok")
        self.assertFalse(any(
            REFERENCE_HEADER in m.content
            and "UNIQUE_FOLLOWUP_PHRASE" in m.content
            for m in followup
        ))

    def test_previous_selection_is_ignored_when_topic_changed(self):
        md = self.docs / "old_topic.md"
        md.write_text("# Old\nA passage from the previous topic.\n", encoding="utf-8")
        fm = self.make_files(embedder=None)
        rec, _ = fm.upload(md, chat_id="chat1", start_worker=False)
        section = fm.library.get_sections(rec.file_id)[0]
        previous = FileSelection(
            sections=[
                SelectedSection(
                    section_id=section.section_id,
                    file_id=section.file_id,
                    file_name=rec.name,
                    location=section.location,
                    text=section.text,
                    score=1.0,
                )
            ],
            query_used="old topic",
        )

        selection = fm.select_for_turn(
            "chat1",
            "continue",
            l1_max_tokens=1000,
            l1_used_tokens=0,
            same_topic=False,
            followup=True,
            previous_selection=previous,
        )

        self.assertEqual(selection.sections, [])
        self.assertIsNone(selection.prompt_message)
        self.assertEqual(selection.query_used, "continue")

    def test_topic_links_persist_across_restart_and_update_topic_card(self):
        md = self.docs / "contract.md"
        md.write_text(
            "# Cancellation\n"
            "The cancellation clause charges a 17 percent fee after signing.\n"
            "# Renewal\n"
            "Renewal requires written notice thirty days before expiration.\n",
            encoding="utf-8",
        )
        cid = "linked"
        fm = self.make_files(config=FilesConfig(min_score=0.15))
        record, _ = fm.upload(md, chat_id=cid, start_worker=True)
        self.assertTrue(fm.wait_idle(timeout=10))

        class TopicWordsEmbedder:
            def embed_documents(self, texts, titles=None):
                return words_embedder(texts)

            def embed_query(self, texts):
                return words_embedder(texts)

        topic_embedder = TopicWordsEmbedder()
        topic_index = TopicIndex(
            topic_embedder,
            path=str(self.dir / "l3_chroma"),
            collection=f"topics-{cid}",
        )
        mgr = self.make_manager(
            fm,
            cid,
            decisions={1: "new", 2: "new"},
            topic_index=topic_index,
        )

        self.say(mgr, "cancellation clause fee after signing", reply="The clause charges 17 percent.")
        selected = mgr.last_selection.sections
        self.assertTrue(selected)
        section_id = selected[0].section_id
        self.assertEqual(
            [sid for _, sid, _ in mgr.store.topic_file_links(1)],
            [section_id],
        )

        self.say(mgr, "astronomy exoplanets", reply="A separate subject.")
        topic = mgr.topics.get(1)
        self.assertIn("contract.md", topic.card.entities)
        self.assertEqual(topic_index._known[1][0], topic_index._fingerprint(topic.card))
        self.assertGreater(topic_index.search("back to the contract", [topic])[1], 0.0)
        mgr.close()

        restarted_index = TopicIndex(
            topic_embedder,
            path=str(self.dir / "l3_chroma"),
            collection=f"topics-{cid}",
        )
        resumed = self.make_manager(
            fm,
            cid,
            decisions={1: ("return", 1)},
            topic_index=restarted_index,
        )
        prompt = self.say(resumed, "plutonium decay equation")
        self.assertTrue(any(section.section_id == section_id for section in resumed.last_selection.sections))
        self.assertTrue(any("17 percent fee" in message.content for message in prompt))

        fm.detach(record.name, cid)
        detached = fm.select_for_turn(
            cid,
            "plutonium decay equation",
            l1_max_tokens=1200,
            l1_used_tokens=0,
            topic_section_ids=[section_id],
        )
        self.assertEqual(detached.sections, [])
        fm.attach(record.file_id, cid)
        fm.forget(record.file_id)
        forgotten = fm.select_for_turn(
            cid,
            "plutonium decay equation",
            l1_max_tokens=1200,
            l1_used_tokens=0,
            topic_section_ids=[section_id],
        )
        self.assertEqual(forgotten.sections, [])

    def test_topic_links_rank_best_first_cap_two_and_can_be_disabled(self):
        md = self.docs / "ranked.md"
        md.write_text(
            "# A\nThe crimson lighthouse marks the northern harbor entrance.\n"
            "# B\nThe amber buoy marks the western shipping channel.\n"
            "# C\nThe violet beacon marks the southern reef boundary.\n",
            encoding="utf-8",
        )
        config = FilesConfig(min_score=1.01)
        fm = self.make_files(config=config)
        record, _ = fm.upload(md, chat_id="chat1", start_worker=True)
        self.assertTrue(fm.wait_idle(timeout=10))
        sections = fm.library.get_sections(record.file_id)
        query = "amber buoy western shipping channel"
        expected = [sid for sid, _, _ in fm._score_sections(query, [record.file_id])[:2]]

        selection = fm.select_for_turn(
            "chat1",
            query,
            l1_max_tokens=1200,
            l1_used_tokens=0,
            topic_section_ids=[section.section_id for section in reversed(sections)],
        )
        self.assertEqual([section.section_id for section in selection.sections], expected)
        self.assertLessEqual(len(selection.sections), 2)

        disabled = self.make_files(
            config=FilesConfig(min_score=1.01, topic_links_enabled=False)
        )
        without_links = disabled.select_for_turn(
            "chat1",
            query,
            l1_max_tokens=1200,
            l1_used_tokens=0,
            topic_section_ids=[section.section_id for section in sections],
        )
        self.assertEqual(without_links.sections, [])

    def test_embedding_model_change_rebuilds_without_mixed_vectors_and_resumes(self):
        pdf = make_pdf(
            self.docs / "model-switch.pdf",
            [f"Model switch page {page} contains unique text." for page in range(1, 5)],
        )
        config = FilesConfig(embed_batch_size=1)

        class FirstEmbedder:
            def __call__(self, texts):
                return [[1.0, 0.0] for _ in texts]

        first = self.make_files(embedder=FirstEmbedder(), config=config)
        record, _ = first.upload(pdf, chat_id="model-chat", start_worker=True)
        self.assertTrue(first.wait_idle(timeout=10))
        self.assertEqual(first.library.get_file(record.file_id).embedding_model, "FirstEmbedder")
        first.close()

        holder: dict[str, FileManager] = {}

        class SecondEmbedder:
            def __init__(self, interrupt=False):
                self.interrupt = interrupt
                self.calls = 0

            def __call__(self, texts):
                self.calls += 1
                if self.interrupt and self.calls == 1:
                    holder["fm"].stop_worker(timeout=0)
                return [[0.0, 1.0] for _ in texts]

        second = self.make_files(embedder=SecondEmbedder(interrupt=True), config=config)
        holder["fm"] = second
        worker = second.start_worker(requeue_pending=True)
        self.assertTrue(worker.wait_idle(timeout=10))
        mid = second.library.get_file(record.file_id)
        self.assertEqual(mid.status, "embedding")
        self.assertEqual(mid.embedded_sections, 1)
        self.assertEqual(mid.embedding_model, "SecondEmbedder")
        ids, metadata, vectors = second.index.get_file_embeddings([record.file_id])
        self.assertEqual(len(ids), 1)
        self.assertTrue(all(item["model"] == "SecondEmbedder" for item in metadata))
        self.assertEqual(vectors, [[0.0, 1.0]])
        second.close()

        resumed = self.make_files(embedder=SecondEmbedder(), config=config, auto_start=True)
        self.assertTrue(resumed.wait_idle(timeout=10))
        done = resumed.library.get_file(record.file_id)
        self.assertEqual(done.status, "ready")
        self.assertEqual(done.embedded_sections, 4)
        self.assertEqual(done.embedding_model, "SecondEmbedder")
        ids, metadata, vectors = resumed.index.get_file_embeddings([record.file_id])
        self.assertEqual(len(ids), 4)
        self.assertTrue(all(item["model"] == "SecondEmbedder" for item in metadata))
        self.assertTrue(all(vector == [0.0, 1.0] for vector in vectors))

    def test_ac12_reset_detach_delete_chat_forget_lifecycle(self):
        md = self.docs / "shared.md"
        md.write_text("# Shared\nShared policy document text for lifecycle test.\n", encoding="utf-8")
        fm = self.make_files(auto_start=False)

        def build(store, l3, files=None):
            return ContextManager(
                l1=L1(500), l2=L2(), topics=TopicTable(), page_table=PageTable(),
                segmenter=KeywordSegmenter(), router=KeywordRouter(),
                card_writer=FakeCardWriter(), l3=l3, store=store, files=files,
            )

        sessions = SessionManager(build, self.dir, use_l3=False, files=fm)
        self.addCleanup(sessions.close)
        m1 = sessions.create("Chat One")
        c1 = sessions.current_id
        rec, _ = fm.upload(md, chat_id=c1, start_worker=True)
        self.assertTrue(fm.wait_idle(timeout=10))
        m1.prepare_context("hello one")
        m1.record_reply("reply one")

        m2 = sessions.create("Chat Two")
        c2 = sessions.current_id
        fm.attach(rec.file_id, c2)
        m2.prepare_context("hello two")
        m2.record_reply("reply two")

        # 1. Reset keeps library file AND attachment, clears pages/topic_files/pastes after backup
        m2.store._db.execute("INSERT INTO topic_files VALUES (1, ?, ?, 'now')", (rec.file_id, f"{rec.file_id}:0"))
        m2.store._db.execute("INSERT INTO pastes VALUES ('p1', 'huge', 10, 'now')")
        m2.store._db.commit()
        backup = m2.reset()
        self.assertTrue(backup.exists())
        self.assertEqual(m2.store._db.execute("SELECT COUNT(*) FROM topic_files").fetchone()[0], 0)
        self.assertEqual(m2.store._db.execute("SELECT COUNT(*) FROM pastes").fetchone()[0], 0)
        self.assertEqual([f.file_id for f in fm.list_files(chat_id=c2)], [rec.file_id])
        self.assertIsNotNone(fm.library.get_file(rec.file_id))

        # 2. Detach keeps library file and Chroma embeddings
        fm.detach(rec.name, c2)
        self.assertEqual(fm.list_files(chat_id=c2), [])
        self.assertIsNotNone(fm.library.get_file(rec.file_id))
        self.assertEqual(fm.index.count(), 1)

        # 3. Delete chat keeps library file and other chat's attachment
        fm.attach(rec.file_id, c2)
        sessions.delete(c2, backup=False)
        self.assertEqual(fm.library.chats_using(rec.file_id), [c1])
        self.assertIsNotNone(fm.library.get_file(rec.file_id))

        # 4. Forget asks which chats use it, respects 'no', deletes on 'yes'
        sessions.open(c1)
        chat = Chat(sessions)
        prompts: list[str] = []
        with patch("builtins.input", side_effect=lambda q: (prompts.append(q), "no")[1]):
            chat.command(f"/forget {rec.name}")
        self.assertTrue(prompts and c1 in prompts[0], prompts)
        self.assertIsNotNone(fm.library.get_file(rec.file_id))

        out2 = io.StringIO()
        with patch("builtins.input", side_effect=["yes"]), contextlib.redirect_stdout(out2):
            chat.command(f"/forget {rec.name}")
        self.assertIsNone(fm.library.get_file(rec.file_id))
        self.assertEqual(fm.library.get_sections(rec.file_id), [])
        self.assertEqual(fm.index.count(), 0)

    def test_ac13_worker_never_touches_context_manager(self):
        # Verify by AST that worker/library/reader/l4 modules never import or mention ContextManager
        for rel in ("prism/files.py", "prism/readers.py", "prism/storage/library.py", "prism/storage/l4.py"):
            src = (ROOT / rel).read_text(encoding="utf-8")
            self.assertNotIn("context_manager", src, rel)
            self.assertNotIn("import ContextManager", src, rel)

        md = self.docs / "isolated.md"
        md.write_text("# Isolated\nWorker runs with zero ContextManager constructed.\n", encoding="utf-8")
        db_path = self.dir / "isolated_library.db"
        chroma_dir = self.dir / "isolated_chroma"

        script = (
            "import sys\n"
            "from pathlib import Path\n"
            "import prism.context_manager as cm\n"
            "def boom(*a, **kw): raise AssertionError('ContextManager must never be constructed!')\n"
            "cm.ContextManager.__init__ = boom\n"
            "from prism.readers import read_document, split_into_sections, build_basic_card\n"
            "from prism.storage.library import LibraryStore, sha256_file\n"
            "from prism.storage.l4 import L4\n"
            "from prism.files import EmbedWorker\n"
            "p = Path(sys.argv[1])\n"
            "db = Path(sys.argv[2])\n"
            "ch = sys.argv[3]\n"
            "def emb(texts): return [[float(len(t)), 1.0] for t in texts]\n"
            "with LibraryStore(db) as store:\n"
            "    secs = split_into_sections(read_document(p))\n"
            "    rec, _ = store.add_file(file_id=sha256_file(p), name=p.name, file_type='.md', "
            "        size=p.stat().st_size, mtime_ns=p.stat().st_mtime_ns, source_path=str(p), "
            "        card=build_basic_card(p.name, secs), sections=secs)\n"
            "idx = L4(ch, 'prism_l4_library')\n"
            "worker = EmbedWorker(db, idx, emb, batch_size=4)\n"
            "worker.start(requeue_pending=True)\n"
            "assert worker.wait_idle(timeout=10)\n"
            "worker.stop()\n"
            "with LibraryStore(db) as store:\n"
            "    assert store.get_file(rec.file_id).status == 'ready'\n"
            "print('ISOLATED_OK')\n"
        )
        env = {**os.environ, "PYTHONPATH": str(ROOT), "PYTHONDONTWRITEBYTECODE": "1"}
        proc = subprocess.run(
            [sys.executable, "-c", script, str(md), str(db_path), str(chroma_dir)],
            env=env,
            capture_output=True,
            text=True,
            timeout=30,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr + proc.stdout)
        self.assertIn("ISOLATED_OK", proc.stdout)

    def test_chat_turn_does_not_wait_for_background_embedding(self):
        started = threading.Event()
        release = threading.Event()

        class GatedEmbedder:
            def embed_documents(self, texts):
                started.set()
                if not release.wait(timeout=5):
                    raise TimeoutError("test embedder was not released")
                return words_embedder(texts)

            def embed_query(self, query):
                texts = query if isinstance(query, list) else [query]
                vectors = words_embedder(texts)
                return vectors if isinstance(query, list) else vectors[0]

        md = self.docs / "background.md"
        md.write_text("# Background\nThe worker is embedding this file.\n", encoding="utf-8")
        fm = self.make_files(embedder=GatedEmbedder(), auto_start=False)
        fm.upload(md, chat_id="chat1", start_worker=True)
        self.assertTrue(started.wait(timeout=5))

        mgr = self.make_manager(fm, "chat1")
        completed = threading.Event()
        result = {}

        def prepare_turn():
            try:
                result["prompt"] = mgr.prepare_context("ask while indexing")
            except BaseException as exc:
                result["error"] = exc
            finally:
                completed.set()

        turn = threading.Thread(target=prepare_turn, daemon=True)
        try:
            turn.start()
            self.assertTrue(completed.wait(timeout=3), "chat turn blocked on background embedding")
        finally:
            release.set()
            turn.join(timeout=3)
        self.assertFalse(turn.is_alive())
        self.assertNotIn("error", result)
        self.assertEqual(result["prompt"][-1].content, "ask while indexing")
        self.assertTrue(fm.wait_idle(timeout=5))

    def test_chat_commands_and_followup_keep_sections(self):
        md = self.docs / "policy.md"
        md.write_text("# Refund\nCustomers may request a refund within 30 days.\n", encoding="utf-8")
        fm = self.make_files(config=FilesConfig(min_score=0.05))

        def build(store, l3, files=None):
            return ContextManager(
                l1=L1(800), l2=L2(), topics=TopicTable(), page_table=PageTable(),
                segmenter=KeywordSegmenter(), router=KeywordRouter(),
                card_writer=FakeCardWriter(), l3=l3, store=store, files=files,
            )

        sessions = SessionManager(build, self.dir, use_l3=False, files=fm)
        self.addCleanup(sessions.close)
        sessions.create("Docs")
        chat = Chat(sessions)

        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            chat.command(f'/upload "{md}"')
            chat.command("/files")
            chat.command("/library")
            chat.command("/detach policy.md")
            chat.command("/attach policy.md")
        text = out.getvalue()
        self.assertIn("Uploaded: policy.md", text)
        self.assertIn("Detached: policy.md", text)
        self.assertIn("Attached: policy.md", text)
        self.assertTrue(fm.wait_idle(timeout=10))

        # Bare follow-up ("continue") keeps last turn's file sections
        m = sessions.current
        p1 = m.prepare_context("refund 30 days")
        self.assertTrue(any("30 days" in x.content for x in p1))
        m.record_reply("noted")
        p2 = m.prepare_context("continue")
        self.assertTrue(any("30 days" in x.content for x in p2))


class SelectionBudgetTests(FilesCase):
    def test_budget_fraction_is_clamped_and_must_be_positive(self):
        with self.assertRaises(ValueError):
            FilesConfig(budget_fraction=0)
        with self.assertRaises(ValueError):
            FilesConfig(budget_fraction=-0.1)
        self.assertEqual(FilesConfig(budget_fraction=1.0).budget_fraction, 0.35)

    def test_fit_to_budget_caps_topic_links_counts_cards_and_drops_low_priority(self):
        txt = self.docs / "budget.md"
        txt.write_text("# Budget\nSource material for budget selection tests.\n", encoding="utf-8")
        fm = self.make_files(embedder=None, config=FilesConfig(max_sections=8))
        record, _ = fm.upload(txt, chat_id="chat1", start_worker=False)

        def candidate(section_id, text, score, *, is_card=False):
            return SelectedSection(
                section_id=section_id,
                file_id=record.file_id,
                file_name=record.name,
                location="file card" if is_card else "section",
                text=text,
                score=score,
                is_card=is_card,
            )

        regular = [candidate(f"regular-{i}", f"regular item {i}", 1.0 - i / 10) for i in range(3)]
        topic_linked = [
            candidate(f"topic-{i}", f"topic-linked item {i}", 0.2 - i / 10)
            for i in range(3)
        ]
        chosen, message, _ = fm._fit_to_budget(
            [record],
            regular + topic_linked,
            [],
            allowed_tokens=10000,
        )
        self.assertIsNotNone(message)
        self.assertEqual(len(chosen), 4)
        self.assertEqual(
            [section.section_id for section in chosen],
            ["regular-0", "regular-1", "regular-2", "topic-0"],
        )

        ordered = [
            candidate("high", "H" * 8, 0.9),
            candidate("middle", "M" * 8, 0.5),
            candidate("low", "L" * 1000, 0.1),
        ]
        first_two_tokens = estimate_tokens(fm._format_block([record], ordered[:2], []))
        all_three_tokens = estimate_tokens(fm._format_block([record], ordered, []))
        self.assertGreater(all_three_tokens, first_two_tokens)
        chosen, _, tokens = fm._fit_to_budget([record], ordered, [], first_two_tokens)
        self.assertEqual([section.section_id for section in chosen], ["high", "middle"])
        self.assertEqual(tokens, first_two_tokens)

        card = candidate("card", "A long card summary: " + "C" * 600, 0.0, is_card=True)
        card_tokens = estimate_tokens(fm._format_block([record], [card], []))
        chosen, message, tokens = fm._fit_to_budget([record], [card], [], card_tokens - 1)
        self.assertEqual(len(chosen), 1)
        self.assertIsNotNone(message)
        self.assertLess(len(chosen[0].text), len(card.text))
        self.assertLessEqual(tokens, card_tokens - 1)
        chosen, message, tokens = fm._fit_to_budget([record], [card], [], card_tokens)
        self.assertEqual(chosen, [card])
        self.assertIsNotNone(message)
        self.assertEqual(tokens, card_tokens)

    def test_tiny_budget_truncates_top_section_and_drops_file_list_before_failing(self):
        txt = self.docs / "tiny-budget.md"
        txt.write_text("# Tiny\nSmall budget test.", encoding="utf-8")
        fm = self.make_files(embedder=None)
        record, _ = fm.upload(txt, chat_id="chat1", start_worker=False)

        section = SelectedSection(
            section_id="long",
            file_id=record.file_id,
            file_name=record.name,
            location="page 1",
            text="Important evidence " * 100,
            score=0.9,
            priority=0,
        )
        empty = SelectedSection(**{**section.__dict__, "text": ""})
        with_list_floor = estimate_tokens(fm._format_block([record], [empty], []))
        without_list_floor = estimate_tokens(
            fm._format_block([record], [empty], [], include_file_list=False)
        )
        self.assertGreater(with_list_floor, without_list_floor)

        chosen, message, tokens = fm._fit_to_budget(
            [record], [section], [], with_list_floor - 1
        )
        self.assertIsNotNone(message)
        self.assertEqual(len(chosen), 1)
        self.assertTrue(chosen[0].text)
        self.assertLess(len(chosen[0].text), len(section.text))
        self.assertNotIn("Attached files:", message.content)
        self.assertLessEqual(tokens, with_list_floor - 1)

        chosen, message, tokens = fm._fit_to_budget(
            [record], [section], [], without_list_floor - 1
        )
        self.assertEqual(chosen, [])
        self.assertIsNone(message)
        self.assertEqual(tokens, 0)

    def test_fit_drops_lowest_score_within_each_priority_group_first(self):
        txt = self.docs / "priority.md"
        txt.write_text("# Priority\nSelection priority test.", encoding="utf-8")
        fm = self.make_files(embedder=None)
        record, _ = fm.upload(txt, chat_id="chat1", start_worker=False)

        def item(section_id, text, score, priority):
            return SelectedSection(
                section_id=section_id,
                file_id=record.file_id,
                file_name=record.name,
                location="page 1",
                text=text,
                score=score,
                priority=priority,
            )

        best = item("best", "B" * 10, 0.9, 0)
        weak = item("weak", "W" * 1000, 0.1, 0)
        general = item("general", "G" * 100, 0.95, 1)
        allowed = estimate_tokens(fm._format_block([record], [best], []))
        chosen, _, tokens = fm._fit_to_budget(
            [record], [general, weak, best], [], allowed
        )
        self.assertEqual([section.section_id for section in chosen], ["best"])
        self.assertLessEqual(tokens, allowed)


class PerformanceTests(FilesCase):
    def test_perf_300_page_pdf_stage1_and_embed_timing(self):
        pages = [
            f"Chapter {i // 20 + 1} Page {i}. "
            + ("Standard operational guideline text describing procedures and compliance checks. " * 6)
            for i in range(1, 301)
        ]
        pdf = make_pdf(self.docs / "manual_300p.pdf", pages)

        fm = self.make_files(config=FilesConfig(embed_batch_size=32))
        t0 = time.perf_counter()
        rec, created = fm.upload(pdf, chat_id="perf", start_worker=False)
        stage1_sec = time.perf_counter() - t0
        self.assertTrue(created)
        self.assertGreaterEqual(rec.total_sections, 300)

        t1 = time.perf_counter()
        worker = fm.start_worker(requeue_pending=True)
        self.assertTrue(worker.wait_idle(timeout=60))
        embed_sec = time.perf_counter() - t1
        per_sec_ms = (embed_sec / rec.total_sections) * 1000.0
        print(
            f"\n[PERF] 300-page PDF ({rec.total_sections} sections): "
            f"stage1={stage1_sec:.3f}s, embed_total={embed_sec:.3f}s, "
            f"embed_per_section={per_sec_ms:.3f}ms (word-count embedder)"
        )
        self.assertEqual(fm.library.get_file(rec.file_id).status, "ready")


if __name__ == "__main__":
    unittest.main()
