"""Extract one PDF in a killable child process; stdout is strict UTF-8."""
import sys
import unicodedata


def invalid_glyph(char: str) -> bool:
    """Whether pypdf produced an unencodable, noncharacter or control glyph."""
    point = ord(char)
    return (char == "\ufffd"
            or (unicodedata.category(char) == "Cc" and char not in "\t\n\r\v\f")
            or 0xD800 <= point <= 0xDFFF
            or 0xFDD0 <= point <= 0xFDEF
            or point & 0xFFFF in (0xFFFE, 0xFFFF))


def main() -> int:
    try:
        from pypdf import PdfReader
    except ImportError as ex:
        sys.stderr.buffer.write(f"pypdf import failed: {ex}\n".encode("utf-8", errors="replace"))
        return 2
    try:
        reader = PdfReader(sys.argv[1])
        text = "\n".join(page.extract_text() or "" for page in reader.pages)
    except OSError as ex:
        sys.stderr.buffer.write(
            f"{type(ex).__name__}: {ex}\n".encode("utf-8", errors="replace"))
        return 3
    except Exception as ex:
        sys.stderr.buffer.write(
            f"{type(ex).__name__}: {ex}\n".encode("utf-8", errors="replace"))
        return 1
    bad = sum(invalid_glyph(char) for char in text)
    # Sparse broken font mappings are common in otherwise valid documents. Keep
    # the useful text with visible replacements; reject predominantly bad output.
    if bad > 4 and bad * 100 > len(text):
        sys.stderr.buffer.write(
            f"dense undefined PDF glyph mapping: {bad}/{len(text)} characters\n".encode())
        return 1
    clean = "".join("\ufffd" if invalid_glyph(char) else char for char in text)
    sys.stdout.buffer.write(clean.encode("utf-8"))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
