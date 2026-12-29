"""Prompts and settings as Automatic1111, Forge, Forge Neo and Civitai's generator write them: as plain text.

    a red fox in the snow <lora:winter:0.8>
    Negative prompt: blurry
    Steps: 20, Sampler: Euler a, CFG scale: 7, Seed: 1234, Size: 512x768, Model: dreamshaper_8

A PNG has it in a text block called "parameters", a JPEG or WebP in the EXIF field UserComment, a clip in a tag.
texts() gets it out of a picture, and find() takes it apart. comfy.read_all() uses both.
"""
import json
import re
import struct
import zlib

# the line with the settings: it starts with the steps, or is Civitai's own for a model that has none
SETTINGS = re.compile(r"^(?:Steps: *\d+ *(?:,|$)|[A-Z][\w .-]{0,40}: .*Civitai resources: *\[|Civitai resources: *\[)")
NEGATIVE = "Negative prompt:"
NAME = re.compile(r"([^\W\d_][\w .()/-]*?): *")  # the name of a setting, up to its colon
LORA = re.compile(r"<(?:lora|lyco):([^:<>]+)(?::([^:<>]*))?[^<>]*>", re.IGNORECASE)

# the names that are written in another way for ComfyUI's files, so a setting is called the same everywhere
LABELS = {"CFG scale": "CFG", "Schedule type": "Scheduler"}
FIRST = ("Model", "Model hash", "Seed", "Sampler", "Scheduler", "Steps", "CFG", "Size")  # shown first, in this order
# only of use to the program that wrote them, or shown in another way
LEFT_OUT = {"Hashes", "Lora hashes", "TI hashes", "Civitai resources", "Civitai metadata"}
CIVITAI_KINDS = {"checkpoint": "Model", "lora": "LoRA", "locon": "LoRA", "lycoris": "LoRA", "dora": "LoRA",
                 "vae": "VAE", "embed": "Embedding", "embedding": "Embedding", "textualinversion": "Embedding"}


def find(texts):
    """(positive prompt, negative prompt, [(setting, value), ...]) from the first text that is written this way,
    or None when none of them is."""
    for text in texts:
        lines = text.replace("\r\n", "\n").strip("\0\n ").split("\n")
        at = next((i for i in reversed(range(len(lines))) if SETTINGS.match(lines[i].strip())), None)
        if at is None:
            continue
        above = lines[:at]
        cut = next((i for i, line in enumerate(above) if line.strip().startswith(NEGATIVE)), len(above))
        positive = "\n".join(above[:cut]).strip()
        negative = "\n".join(above[cut:]).strip().removeprefix(NEGATIVE).strip()
        return positive, negative, _rows(_split(lines[at].strip()), positive)
    return None


def _split(line):
    """The settings line as {name: value}. A value ends at the next comma, unless it is in quotes or is JSON."""
    found, at, json_at = {}, 0, json.JSONDecoder()
    while match := NAME.search(line, at):
        at = match.end()
        value = None
        if line[at:at + 1] in ('"', "[", "{"):
            try:
                value, at = json_at.raw_decode(line, at)
            except (ValueError, RecursionError):
                pass  # not JSON after all: up to the comma, as the others
        if value is None:
            end = line.find(",", at)
            end = len(line) if end < 0 else end
            value, at = line[at:end].strip(), end
        found[match.group(1)] = value
    return found


def _rows(settings, positive):
    """The settings as rows to show, named and ordered as those from ComfyUI's files."""
    rows = []
    model_hash, lora_hashes = _hashes(settings)
    used = [(name.strip(), strength.strip()) for name, strength in LORA.findall(positive)]
    mentioned = {name.casefold() for name, _strength in used}
    for name, strength in used + [(name, "") for name in lora_hashes if name.casefold() not in mentioned]:
        rows.append(("LoRA", name))
        if strength:
            rows.append(("LoRA strength", strength))
        found = next((value for other, value in lora_hashes.items() if other.casefold() == name.casefold()), "")
        if found:  # right after its LoRA: civitai.hashes() finds them by that
            rows.append(("LoRA hash", found))
    resources = settings.get("Civitai resources")
    for resource in resources if isinstance(resources, list) else ():
        rows += _resource(resource)
    named = {LABELS.get(name, name): value for name, value in settings.items() if name not in LEFT_OUT}
    if model_hash and "Model" in named:
        named.setdefault("Model hash", model_hash)
    if size := re.fullmatch(r"(\d+) *x *(\d+)", str(named.get("Size", ""))):
        named["Size"] = f"{size[1]} × {size[2]}"
    for name in [*(name for name in FIRST if name in named), *(name for name in named if name not in FIRST)]:
        value = named[name]
        value = value if isinstance(value, str) else json.dumps(value, ensure_ascii=False)
        if value.strip():
            rows.append((name, value.strip()))
    return rows


def _hashes(settings):
    """The fingerprints of the model and the LoRAs: (the model's, {LoRA: its}). There are two ways to write them:
    Lora hashes: "winter: 7c6bad76eb54, snow: ..."  and  Hashes: {"model": "879db523c3", "lora:winter": "..."}"""
    model, loras = "", {}
    both = settings.get("Hashes")
    for name, value in both.items() if isinstance(both, dict) else ():
        if isinstance(value, str) and name.lower() == "model":
            model = value
        elif isinstance(value, str) and name.lower().startswith("lora:"):
            loras[name[5:].strip()] = value
    listed = settings.get("Lora hashes")
    for part in listed.split(",") if isinstance(listed, str) else ():
        name, colon, value = part.rpartition(":")
        if colon and name.strip():
            loras[name.strip()] = value.strip()
    return model, loras


def _resource(resource):
    """The rows of one model or LoRA in Civitai's own list. Often it has only its number there, not its name."""
    if not isinstance(resource, dict):
        return []
    names = [str(resource[key]) for key in ("modelName", "modelVersionName") if resource.get(key)]
    number = resource.get("modelVersionId")
    if not names and not number:
        return []
    kind = str(resource.get("type") or "")
    label = CIVITAI_KINDS.get(kind.lower().replace(" ", ""), kind.capitalize() or "Resource")
    rows = [(label, " ".join(names) or f"Civitai ID {number}")]
    weight = resource.get("weight")
    if label == "LoRA" and isinstance(weight, (int, float)) and not isinstance(weight, bool):
        rows.append(("LoRA strength", f"{weight:g}"))
    return rows


def texts(path):
    """The texts in a picture that may be written this way. Only its headers are read, so it is quick."""
    return [*_png_texts(path), user_comment(path)]


def _png_texts(path):
    """A PNG's text blocks. Qt can read them too, but it puts all lines on one, and here the lines matter."""
    found = []
    try:
        with open(path, "rb") as file:
            for kind, length in _png_blocks(file):
                if kind not in (b"tEXt", b"zTXt", b"iTXt"):
                    continue
                _name, _zero, body = file.read(length).partition(b"\0")
                if kind == b"tEXt":
                    found.append(_letters(body))
                elif kind == b"zTXt":  # a byte for how it is packed, and then the text
                    found.append(_letters(zlib.decompress(body[1:])))
                else:  # whether it is packed, how, the language, the name in that language, and then the text
                    text = body[2:].split(b"\0", 2)[-1]
                    found.append((zlib.decompress(text) if body[:1] == b"\1" else text).decode("utf-8", "replace"))
    except (OSError, struct.error, zlib.error):
        pass  # not readable, or damaged: what was found until then
    return found


def _letters(data):
    """PNG says latin-1 for the plain blocks, but some programs write UTF-8 in them."""
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError:
        return data.decode("latin-1")


def _png_blocks(file):
    """(kind, length) of each block of an open PNG, with the file at the start of what is in it."""
    file.seek(0)
    if file.read(8) != b"\x89PNG\r\n\x1a\n":
        return
    while len(head := file.read(8)) == 8:
        length, kind = struct.unpack(">I4s", head)
        at = file.tell()
        yield kind, length
        file.seek(at + length + 4)  # past it, and the check number after it


# ----- EXIF: a table of numbered fields. UserComment is in a second table, which a field of the first one points to
EXIF_TABLE, USER_COMMENT = 0x8769, 0x9286


def user_comment(path):
    """The text in a JPEG, WebP or PNG picture's UserComment field, or "" when it has none."""
    try:
        with open(path, "rb") as file:
            data = _exif(file)
            if not data or data[:2] not in (b"II", b"MM"):
                return ""
            order = "<" if data[:2] == b"II" else ">"
            table = _field(data, order, struct.unpack_from(order + "I", data, 4)[0], EXIF_TABLE)
            comment = table and _field(data, order, table[1], USER_COMMENT)
            if not comment:
                return ""
            length, at = comment
            return _comment_text(data[at:at + length])
    except (OSError, struct.error):  # not readable, or damaged
        return ""


def _field(data, order, table, wanted):
    """(length, value) of a field in the table that starts there; for a long one the value is where it is. Or None."""
    for i in range(struct.unpack_from(order + "H", data, table)[0]):
        tag, _kind, length, value = struct.unpack_from(order + "HHII", data, table + 2 + 12 * i)
        if tag == wanted:
            return length, value
    return None


def _exif(file):
    """The EXIF data of an open picture: only its headers are read, not the picture itself."""
    start = file.read(12)
    if start.startswith(b"\xff\xd8"):  # JPEG: blocks of FF, kind, length
        file.seek(2)
        while len(head := file.read(4)) == 4 and head[0] == 0xFF and head[1] != 0xDA:  # DA: the picture begins
            length = struct.unpack(">H", head[2:])[0] - 2
            if length < 0:
                return b""
            if head[1] == 0xE1:
                body = file.read(length)
                if body.startswith(b"Exif\0\0"):
                    return body[6:]
            else:
                file.seek(length, 1)
    elif start[:4] == b"RIFF" and start[8:] == b"WEBP":  # blocks of kind, length, and a filler byte when it is odd
        while len(head := file.read(8)) == 8:
            length = struct.unpack("<I", head[4:])[0]
            if head[:4] == b"EXIF":
                return file.read(length).removeprefix(b"Exif\0\0")
            file.seek(length + length % 2, 1)
    for kind, length in _png_blocks(file):
        if kind == b"eXIf":
            return file.read(length)
    return b""


def _comment_text(data):
    """UserComment begins with 8 letters that say how it is written. Which way round the two bytes of UNICODE are isn't
    said, and programs differ. Nearly every text has spaces or English letters, whose first byte is a zero."""
    how, text = data[:8], data[8:]
    if how != b"UNICODE\0":
        return text.decode("utf-8", "replace").strip("\0 ")
    order = "utf-16-le" if text[1::2].count(0) > text[::2].count(0) else "utf-16-be"
    return text.decode(order, "replace").strip("\ufeff\0 ")
