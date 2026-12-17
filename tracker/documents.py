"""Validate private copies of sent files and export an editable letter."""
from hashlib import sha256
from io import BytesIO
from pathlib import Path
from zipfile import ZipFile

from django import forms
from docx import Document
from docx.shared import Mm
from lxml import etree

from .career import MAX_PDF, valid_pdf


def letter_docx(text):
    document = Document()
    section = document.sections[0]
    section.page_width, section.page_height = Mm(210), Mm(297)
    document.core_properties.author = ""
    document.core_properties.title = "Cover letter"
    for paragraph in text.replace("\r\n", "\n").split("\n\n"):
        document.add_paragraph(paragraph)
    stream = BytesIO()
    document.save(stream)
    return stream.getvalue()


def readable_document(content, extension):
    """Check structure locally; never render active content or resolve external references."""
    try:
        if extension == ".pdf":
            return valid_pdf(content)
        if extension == ".txt":
            return bool(content.decode("utf-8-sig").strip()) and b"\x00" not in content
        if extension == ".docx":
            with ZipFile(BytesIO(content)) as archive:
                if (len(archive.infolist()) > 1000 or sum(i.file_size for i in archive.infolist()) > 25 * 1024**2
                        or "word/vbaProject.bin" in archive.namelist()):
                    return False
                parser = etree.XMLParser(resolve_entities=False, no_network=True)
                types = etree.fromstring(archive.read("[Content_Types].xml"), parser)
                if not any(node.get("PartName") == "/word/document.xml" and node.get("ContentType") ==
                           "application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"
                           for node in types):
                    return False
                root = etree.fromstring(archive.read("word/document.xml"), parser)
                return root.find("{http://schemas.openxmlformats.org/wordprocessingml/2006/main}body") is not None
    except Exception:
        # Parsers raise a range of errors for truncated, encrypted or malformed inputs.
        return False
    return False


class FilePicker(forms.ClearableFileInput):
    allow_multiple_selected = True


class SentFiles(forms.FileField):
    widget = FilePicker

    def clean(self, data, initial=None):
        if not data:
            return []
        if len(data) > 5:
            raise forms.ValidationError("Archive up to five files at a time.")
        files = {}
        for upload in data:
            file = super().clean(upload)
            if file.size > MAX_PDF:
                raise forms.ValidationError("Each file must be at most 5 MiB.")
            content = file.read(MAX_PDF + 1)
            if not readable_document(content, Path(file.name).suffix.lower()):
                raise forms.ValidationError("Choose readable PDF, DOCX or UTF-8 text files without encryption.")
            digest = sha256(content).hexdigest()
            files[digest] = {"filename": file.name, "content": content, "sha256": digest}
        return list(files.values())


class ArchiveForm(forms.Form):
    files = SentFiles(required=False, label="Exact copies of files sent",
                      help_text="Optional · Up to five PDF, DOCX or TXT files, 5 MiB each. Private archive only.")

    def store(self, application):
        for file in self.cleaned_data["files"]:
            application.submitted_files.get_or_create(sha256=file["sha256"], defaults=file)
