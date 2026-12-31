"""Host-only text readback on approved generated Office copies, never open or select apps."""
import hashlib
import re
from pathlib import Path

from office_preview import output_root
from ports.desktop.excel_display_read import _snapshot
from project_documents import DOCX_LIMIT, docx_segments
from project_pptx import PPTX_LIMIT, MAX_SLIDES
from pptx_text_copy import package


def _bind(root, filename, sha256, suffix, limit, guard):
    if (not callable(guard) or type(filename) is not str
            or Path(filename).name != filename or any(c in filename for c in "\\/:\0")
            or type(sha256) is not str or not re.fullmatch(r"[a-f0-9]{64}", sha256)):
        raise PermissionError("copy_scope")

    def check():
        if guard() is not True:
            raise PermissionError("host_scope")

    check()
    root = output_root(root)
    path = root / filename
    raw, identity = _snapshot(root, path, suffix, limit)
    if hashlib.sha256(raw).hexdigest() != sha256:
        raise PermissionError("copy_hash")

    def recheck():
        check()
        after, observed = _snapshot(root, path, suffix, limit)
        if observed != identity or hashlib.sha256(after).hexdigest() != sha256:
            raise PermissionError("copy_changed")
        check()

    return path, raw, check, recheck


def verify_word_paragraph(root, filename, sha256, paragraph, document, guard):
    """Read a single explicitly approved literal paragraph from a host-owned instance."""
    if type(paragraph) is not int or not 1 <= paragraph <= 256:
        raise PermissionError("paragraph_scope")
    path, raw, check, recheck = _bind(root, filename, sha256, ".docx", DOCX_LIMIT, guard)
    expected = next((text for locator, n, text in docx_segments(raw, literal_only=True)
                     if locator == "paragraph" and n == paragraph), None)
    if expected is None or len(expected.encode("utf-8")) > 4096:
        raise PermissionError("literal_scope")

    def native_check():
        check()
        if (Path(str(document.FullName)) != path or document.ReadOnly is not True
                or document.Saved is not True or document.Application.Visible is not False
                or document.Application.Documents.Count != 1):
            raise PermissionError("document_scope")
        check()

    native_check()
    if document.Paragraphs.Count < paragraph:
        raise PermissionError("paragraph_scope")
    check()
    native = document.Paragraphs.Item(paragraph).Range.Text
    if type(native) is not str or native != expected.replace("\n", "\v") + "\r":
        raise PermissionError("native_text_mismatch")
    recheck()
    native_check()
    return {"state": "text_observed", "writes": 0, "paragraph": paragraph, "text": expected}


def verify_powerpoint_shape(root, filename, sha256, slide, shape, presentation, guard):
    """Read one approved ordinary textbox; compare COM text to the pinned safe package."""
    if (type(slide) is not int or not 1 <= slide <= MAX_SLIDES
            or type(shape) is not str or not re.fullmatch(r"[1-9][0-9]{0,8}", shape)):
        raise PermissionError("shape_scope")
    path, raw, check, recheck = _bind(root, filename, sha256, ".pptx", PPTX_LIMIT, guard)
    # Existing strict plain-shape parser rejects hidden text/fields/external links.
    _, index, expected = package(raw, slide, shape)

    def native_check():
        check()
        if (Path(str(presentation.FullName)) != path or presentation.ReadOnly != -1
                or presentation.Saved != -1 or presentation.Application.Visible != 0
                or presentation.Application.Presentations.Count != 1):
            raise PermissionError("presentation_scope")
        check()

    native_check()
    if presentation.Slides.Count < slide:
        raise PermissionError("slide_scope")
    selected = presentation.Slides.Item(slide)
    if selected.SlideIndex != slide or selected.SlideShowTransition.Hidden != 0:
        raise PermissionError("slide_scope")
    check()
    native = selected.Shapes.Item(index + 1)
    if (native.Id != int(shape) or native.Visible != -1 or native.HasTextFrame != -1
            or native.TextFrame.HasText != -1):
        raise PermissionError("shape_scope")
    value = native.TextFrame.TextRange.Text
    if type(value) is not str or value != expected:
        raise PermissionError("native_text_mismatch")
    recheck()
    native_check()
    if selected.SlideIndex != slide or native.Id != int(shape):
        raise PermissionError("selection_changed")
    check()
    return {"state": "text_observed", "writes": 0, "slide": slide, "shape": shape, "text": expected}