"""Prompts and settings stored in pictures and videos: ComfyUI's are found here, and those that Automatic1111, Forge
and Civitai write in parameters.py. read() and read_all() give both kinds."""
import json
import re
from pathlib import Path
from urllib.parse import unquote

from PySide6.QtGui import QImageReader

from . import civitai, model_files, parameters, video

# how the two kinds of ComfyUI data begin, for finding them in the middle of a file
START = re.compile(r'\{\s*"[^"{}]{1,60}"\s*:\s*\{\s*"(?:inputs|class_type|_meta)"'
                   r'|\{\s*"(?:id|revision|last_node_id|last_link_id|nodes|prompt|workflow)"\s*:')
MB = 1_000_000


def _try_json(text):
    if not isinstance(text, str):
        return None
    stripped = text.strip()
    if not stripped or stripped[0] not in "{[":
        return None
    try:
        return json.loads(stripped)
    except json.JSONDecodeError:
        return None


def _unwrap_json(value, depth=0):
    if depth > 3:
        return value
    if isinstance(value, str):
        parsed = _try_json(value)
        if parsed is not None:
            return _unwrap_json(parsed, depth + 1)
    return value


def _is_api_prompt(obj):
    if not isinstance(obj, dict) or not obj:
        return False
    nodes = [v for v in obj.values() if isinstance(v, dict)]
    if len(nodes) < max(1, len(obj) // 2):
        return False
    return any("class_type" in node or "inputs" in node for node in nodes)


def _is_workflow(obj):
    if not isinstance(obj, dict) or not isinstance(obj.get("nodes"), list) or not obj["nodes"]:
        return False
    first = obj["nodes"][0]
    return isinstance(first, dict) and ("type" in first or "class_type" in first)


def _consider_graph(obj, found):
    obj = _unwrap_json(obj)
    if _is_api_prompt(obj) and found["prompt"] is None:
        found["prompt"] = obj
    elif _is_workflow(obj) and found["workflow"] is None:
        found["workflow"] = obj
    elif isinstance(obj, dict):
        for key in ("prompt", "workflow", "extra_pnginfo"):
            if key in obj:
                _consider_graph(obj[key], found)
        extra = obj.get("extra_pnginfo")
        if isinstance(extra, dict) and "workflow" in extra:
            _consider_graph(extra["workflow"], found)


def _link_id(value):
    if isinstance(value, (list, tuple)) and value and isinstance(value[0], (str, int)):
        return str(value[0])
    return None


def _as_used(prompt):
    """The prompt without the sides of its switches that were off. A switch has the inputs on_true and on_false, and a yes
    or no that is typed in it or in one node behind it. Links to it then go straight to the side that was used, and the
    nodes that nothing leads to any more are left out. A switch whose choice isn't known stays as it is."""
    nodes = {str(name): node for name, node in prompt.items() if isinstance(node, dict) and isinstance(node.get("inputs"), dict)}
    used = {}  # a switch -> what it passes on: a link, or a text or number typed in it
    for name, node in nodes.items():
        inputs = node["inputs"]
        if "on_true" in inputs or "on_false" in inputs:
            choice = inputs.get("switch", inputs.get("boolean"))
            if _link_id(choice) in nodes:
                choice = nodes[_link_id(choice)]["inputs"].get("value")
            if isinstance(choice, bool):
                used[name] = inputs.get("on_true" if choice else "on_false")
    if not used:
        return prompt

    def follow(value):
        passed = set()
        while (name := _link_id(value)) in used and name not in passed:
            passed.add(name)
            value = used[name]
        return value
    linked = {_link_id(value) for node in nodes.values() for value in node["inputs"].values()}
    waiting = [name for name in nodes if name not in linked]  # where the workflow ends, such as the save node
    nodes = {name: {**node, "inputs": {key: follow(value) for key, value in node["inputs"].items()}} for name, node in nodes.items()}
    reached = set()
    while waiting:
        name = waiting.pop()
        if name in nodes and name not in reached:
            reached.add(name)
            waiting += filter(None, map(_link_id, nodes[name]["inputs"].values()))
    return {name: node for name, node in nodes.items() if name in reached and name not in used}


def _node_text(node):
    inputs = node.get("inputs") or {}
    parts = []
    for key in ("text", "text_g", "text_l", "prompt", "string", "value", "wildcard_text"):
        value = inputs.get(key)
        if isinstance(value, str) and value.strip():
            parts.append(value.strip())
    # keep order but drop duplicates
    unique = []
    for part in parts:
        if part not in unique:
            unique.append(part)
    return "\n".join(unique)


def _positive_text(node):
    """What is typed in a node as the positive prompt: in its own "positive" box, or else its text."""
    own = (node.get("inputs") or {}).get("positive")
    return own.strip() if isinstance(own, str) and own.strip() else _node_text(node)


def _walk_text(prompt, node_id, seen, side):
    """Text from the nodes behind a link. Some nodes carry both prompts: side ("positive" or "negative") says which is
    wanted. A node's own input with that name goes first, typed or linked, and its text is for when it has none."""
    node_id = str(node_id)
    if node_id in seen or node_id not in prompt:
        return []
    seen.add(node_id)
    node = prompt.get(node_id)
    if not isinstance(node, dict):
        return []
    inputs = node.get("inputs") or {}
    own = inputs.get(side)
    if isinstance(own, str) and own.strip():
        return [own.strip()]
    if _link_id(own):
        found = _walk_text(prompt, _link_id(own), seen, side)
        if found:
            return found
    text = _node_text(node)
    if text:  # with a negative input of its own, left empty, the text is the positive one
        return [] if side == "negative" and side in inputs else [text]
    found = []
    for name, value in inputs.items():
        if name in ("positive", "negative") and name != side and side in inputs:
            continue
        nxt = _link_id(value)
        if nxt:
            found.extend(_walk_text(prompt, nxt, seen, side))
    return found


def _as_text(value):
    if isinstance(value, bool) or value is None or isinstance(value, (list, dict)):
        return None
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    return str(value)


def _title(node):
    return str((node.get("_meta") or {}).get("title") or "")


def _fmt_num(value):
    if isinstance(value, bool):
        return None
    if isinstance(value, float):
        return f"{value:.4f}".rstrip("0").rstrip(".")
    if isinstance(value, int):
        return str(value)
    return None


def _file_name(value):
    return str(value).replace("\\", "/").split("/")[-1]


def _looks_like_filename(text):
    low = text.strip().lower()
    if "%seed%" in low or "%date" in low:
        return True
    return low.endswith((
        ".png", ".jpg", ".jpeg", ".webp", ".bmp", ".gif",
        ".mp4", ".mov", ".webm", ".mkv",
        ".safetensors", ".ckpt", ".pt", ".gguf",
    ))


def _prompt_candidates(prompt, negatives):
    titled, encoded, linked = [], [], []
    for node in prompt.values():
        if not isinstance(node, dict):
            continue
        title = _title(node).strip().lower()
        kind = str(node.get("class_type") or "").lower()
        text = _positive_text(node)
        if text and not _looks_like_filename(text) and "negative" not in title:
            if title in ("prompt", "positive", "positive prompt") or title.startswith("prompt "):
                titled.append(text)
            elif "cliptext" in kind or "textencode" in kind:
                encoded.append(text)
        link = _link_id((node.get("inputs") or {}).get("prompt"))
        if link:
            for item in _walk_text(prompt, link, set(), "positive"):
                if item and not _looks_like_filename(item) and len(item) > 40:
                    linked.append(item)
    for node in prompt.values():
        if not isinstance(node, dict):
            continue
        kind = str(node.get("class_type") or "").lower()
        if "sampler" not in kind and "guider" not in kind:
            continue
        pos = _link_id((node.get("inputs") or {}).get("positive"))
        if pos:
            linked.extend(item for item in _walk_text(prompt, pos, set(), "positive") if item and not _looks_like_filename(item))
    if titled:
        return titled
    if linked:
        return linked
    return [text for text in encoded if text not in negatives]


def _lora_entries(node):
    inputs = node.get("inputs") or {}
    kind = str(node.get("class_type") or "").lower()
    listed = _try_json(inputs["loras_data"]) if isinstance(inputs.get("loras_data"), str) else None
    for item in listed if isinstance(listed, list) else ():  # the node UltimateLoraLoader: its list is written as text
        if isinstance(item, dict) and isinstance(item.get("lora"), str):
            yield {"lora": unquote(item["lora"]), "strength": item.get("strengthModel"), "on": item.get("enabled", True)}
    for value in inputs.values():
        if isinstance(value, dict) and (value.get("lora") or value.get("lora_name")):
            yield value
        elif isinstance(value, list):
            for item in value:
                if isinstance(item, dict) and (item.get("lora") or item.get("lora_name")):
                    yield item
    name = inputs.get("lora_name") or inputs.get("lora")
    if isinstance(name, str) and "lora" in kind:
        yield {"lora": name, "strength": inputs.get("strength_model", inputs.get("strength")), "on": inputs.get("on", True)}


def _active_loras(prompt):
    found = []
    seen = set()
    for node in prompt.values():
        if not isinstance(node, dict):
            continue
        for entry in _lora_entries(node):
            if "on" in entry and not entry.get("on"):
                continue
            raw = entry.get("lora") or entry.get("lora_name") or ""
            name = _file_name(raw)
            if not name:
                continue
            strength = None
            for key in ("strength", "strength_model", "strength_clip"):
                if isinstance(entry.get(key), (int, float)) and not isinstance(entry.get(key), bool):
                    strength = entry[key]
                    break
            key = (name, None if strength is None else _fmt_num(strength))
            if key not in seen:
                seen.add(key)
                found.append(key)
    return found


def _settings_from_prompt(prompt):
    rows = []
    models = []
    passes = []
    seed = sampler = aspect = first_mp = final_mp = None
    shift_v = shift_a = fps = crf = duration = grain = size = cfg = None
    negatives = []
    everything, prompt = prompt, _as_used(prompt)
    for node in prompt.values():
        if not isinstance(node, dict):
            continue
        kind = str(node.get("class_type") or "")
        low = kind.lower()
        title = _title(node)
        title_l = title.lower()
        inputs = node.get("inputs") or {}
        if "checkpoint" in low or "unet" in low or low in ("diffusionmodelloader", "imagemodelloader"):
            name = inputs.get("ckpt_name") or inputs.get("unet_name") or inputs.get("model_name")
            if isinstance(name, str):
                models.append(_file_name(name))
        if seed is None:
            for key in ("seed", "noise_seed"):
                if isinstance(inputs.get(key), (int, float)) and not isinstance(inputs.get(key), bool):
                    if "seed" in low or "seed" in title_l or "ksampler" in low:
                        seed = _as_text(inputs[key])
                        break
        if "duration" in title_l and isinstance(inputs.get("value"), (int, float)):
            duration = f"{_fmt_num(inputs['value'])} s"
        if isinstance(inputs.get("sampler_name"), str) and "select" not in title_l or low == "ksamplerselect":
            if isinstance(inputs.get("sampler_name"), str):
                sampler = inputs["sampler_name"]
        if low == "basicscheduler" or ("scheduler" in title_l and "steps" in inputs):
            passes.append((title or "Scheduler", inputs.get("scheduler"), inputs.get("steps"), inputs.get("denoise")))
        if isinstance(inputs.get("cfg"), (int, float)) and not isinstance(inputs.get("cfg"), bool):
            cfg = _fmt_num(inputs["cfg"])
        if low == "ksampler" or "ksampleradvanced" in low:
            if isinstance(inputs.get("scheduler"), str):
                passes.append((title or "Sampler", inputs.get("scheduler"), inputs.get("steps"), inputs.get("denoise")))
        if "sampler" in low or "guider" in low:
            neg = _link_id(inputs.get("negative"))
            if neg:
                negatives.extend(_walk_text(prompt, neg, set(), "negative"))
        if low == "resolutionselector":
            if isinstance(inputs.get("aspect_ratio"), str):
                aspect = inputs["aspect_ratio"]
            if isinstance(inputs.get("megapixels"), (int, float)):
                first_mp = inputs["megapixels"]
        if "megapixel" in title_l and isinstance(inputs.get("value"), (int, float)):
            final_mp = inputs["value"]
        if "shift_video" in inputs or "shift_audio" in inputs:
            shift_v = inputs.get("shift_video", shift_v)
            shift_a = inputs.get("shift_audio", shift_a)
        if isinstance(inputs.get("original_fps"), (int, float)):
            fps = _fmt_num(inputs["original_fps"])
        if isinstance(inputs.get("crf"), (int, float)) and not isinstance(inputs.get("crf"), bool):
            crf = _fmt_num(inputs["crf"])
        if "grain" in title_l and isinstance(inputs.get("value"), (int, float)):
            grain = _fmt_num(inputs["value"])
        width, height = inputs.get("width"), inputs.get("height")
        if isinstance(width, (int, float)) and isinstance(height, (int, float)) and not isinstance(width, bool):
            if width >= 64 and height >= 64 and "mask" not in low:
                size = f"{int(width)} × {int(height)}"
    def add(label, value):
        if value not in (None, ""):
            rows.append((label, value))
    loras = _active_loras(prompt)
    if loras:
        for name, strength in loras:
            add("LoRA", name)
            if strength not in (None, ""):
                add("LoRA strength", strength)
    else:
        add("LoRA", "none active")
    add("Model", "\n".join(dict.fromkeys(models)))
    add("Seed", seed)
    add("Duration", duration)
    add("Sampler", sampler)
    add("CFG", cfg)
    if passes:
        for index, (title, sched, steps, denoise) in enumerate(passes):
            label = title or f"Pass {index + 1}"
            low = label.lower()
            if "first" in low:
                label = "First pass"
            elif "second" in low:
                label = "Second pass"
            elif low.startswith("ksampler") or low == "sampler":
                label = "Scheduler"
            bits = []
            if isinstance(sched, str):
                bits.append(sched)
            if isinstance(steps, (int, float)) and not isinstance(steps, bool):
                bits.append(f"{_fmt_num(steps)} steps")
            if isinstance(denoise, (int, float)) and not isinstance(denoise, bool):
                bits.append(f"denoise {_fmt_num(denoise)}")
            add(label, " · ".join(bits))
    add("Aspect", aspect)
    if first_mp is not None and final_mp is not None:
        add("Megapixels", f"{_fmt_num(first_mp)} first, {_fmt_num(final_mp)} final")
    else:
        add("Megapixels", _fmt_num(first_mp if first_mp is not None else final_mp) if (first_mp is not None or final_mp is not None) else None)
    add("Size", size)
    if shift_v is not None or shift_a is not None:
        parts = []
        if isinstance(shift_v, (int, float)):
            parts.append(f"video {_fmt_num(shift_v)}")
        if isinstance(shift_a, (int, float)):
            parts.append(f"audio {_fmt_num(shift_a)}")
        add("Shift", ", ".join(parts))
    if fps is None:  # the clip's own speed, also when it only stands in a node on the unused side of a switch
        found = [(node.get("inputs") or {}).get("original_fps") for node in everything.values() if isinstance(node, dict)]
        fps = next((_fmt_num(value) for value in reversed(found) if isinstance(value, (int, float))), None)
    add("FPS", fps)
    add("CRF", crf)
    add("Grain", grain)
    positives = []
    for item in _prompt_candidates(prompt, negatives):
        if item not in positives:
            positives.append(item)
    unique_neg = []
    for item in negatives:
        if item not in positives and item not in unique_neg and not _looks_like_filename(item):
            unique_neg.append(item)
    return rows, positives, unique_neg


def _settings_from_workflow(workflow):
    rows = []
    prompts, negatives = [], []
    sampler = {}
    for node in workflow.get("nodes") or []:
        if not isinstance(node, dict):
            continue
        kind = str(node.get("type") or node.get("class_type") or "")
        values = node.get("widgets_values") or []
        low = kind.lower()
        title = str(node.get("title") or "")
        if "cliptext" in low or "textencode" in low:
            texts = [v.strip() for v in values if isinstance(v, str) and v.strip()]
            target = negatives if "negative" in title.lower() else prompts
            target.extend(texts)
        elif "checkpoint" in low or low in ("unetloader",):
            names = [_file_name(v) for v in values if isinstance(v, str) and v.strip()]
            if names:
                rows.append(("Model", names[0]))
        elif "lora" in low:
            names = [v for v in values if isinstance(v, str)]
            if names:
                strength = next((v for v in values if isinstance(v, (int, float))), "")
                rows.append(("LoRA", _file_name(names[0])))
                if isinstance(strength, (int, float)) and not isinstance(strength, bool):
                    rows.append(("LoRA strength", _fmt_num(strength)))
                elif strength not in ("", None):
                    rows.append(("LoRA strength", str(strength)))
        elif "ksampler" in low and values:
            if isinstance(values[0], (int, float)) and len(values) >= 5 and isinstance(values[2], (int, float)):
                sampler["Seed"] = _as_text(values[0])
                sampler["Steps"] = _as_text(values[2])
                sampler["CFG"] = _as_text(values[3])
                if isinstance(values[4], str):
                    sampler["Sampler"] = values[4]
                if len(values) > 5 and isinstance(values[5], str):
                    sampler["Scheduler"] = values[5]
    for label in ("Seed", "Steps", "CFG", "Sampler", "Scheduler"):
        if sampler.get(label):
            rows.append((label, sampler[label]))
    return rows, prompts, negatives


def _find_graphs(texts):
    """ComfyUI's two kinds of data: the prompt that ran, and the workflow as drawn on screen."""
    found = {"prompt": None, "workflow": None}
    decoder = json.JSONDecoder()
    for text in texts:
        parsed = _try_json(text)
        if parsed is not None:
            _consider_graph(parsed, found)
            continue
        position = 0
        while match := START.search(text, position):
            try:
                graph, position = decoder.raw_decode(text, match.start())
            except (ValueError, RecursionError):
                position = match.start() + 1
            else:
                _consider_graph(graph, found)
    return found["prompt"], found["workflow"]


def _tags(path):
    """Text that the file's own format has a place for."""
    reader = QImageReader(str(path))
    texts = [reader.text(key) for key in reader.textKeys()]
    if not texts and video.FFPROBE:
        texts = list(video.read_tags(path).values())
    return texts


def _raw(path):
    """The start and end of the file as text: WebP and JPEG pictures keep the data in other places."""
    with open(path, "rb") as file:
        data = file.read(4 * MB)
        size = Path(path).stat().st_size
        if size > len(data):
            file.seek(max(len(data), size - 4 * MB))
            data += b"\n" + file.read()
    # without the zeros, text stored with two bytes per letter can be read too
    return [data.decode("utf-8", "replace"), data.replace(b"\0", b"").decode("utf-8", "replace")]


def names_used(rows):
    """The models and LoRAs among a file's settings, as read() gives them: ([models], [LoRAs]), each once."""
    models, loras = [], []
    for row in rows:
        if not isinstance(row, (list, tuple)) or len(row) != 2 or not isinstance(row[1], str):
            continue
        label, value = row
        if label == "Model":
            models += [name.strip() for name in value.splitlines() if name.strip()]  # several: one a line
        elif label == "LoRA" and value.strip() and value != "none active":
            loras.append(value.strip())
    return list(dict.fromkeys(models)), list(dict.fromkeys(loras))


def _with_fingerprints(rows, others):
    """ComfyUI's settings, with the fingerprints of its model and LoRAs. Some of its save nodes also write the settings as
    Automatic1111 does, and those have them. others: these settings. They are matched by name, without folder and ending."""
    def key(label, name):
        name = _file_name(name).casefold()
        ending = next((ending for ending in model_files.ENDINGS if name.endswith(ending)), "")
        return label, name.removesuffix(ending)

    prints = {key(*row): fingerprint for row, fingerprint in zip(others, civitai.hashes(others))
              if civitai.HASH.fullmatch(fingerprint.lower())}
    found, waiting = [], None  # waiting: the fingerprint's row, which goes after all the rows about its model
    for label, value in rows:
        if waiting and not label.startswith(waiting[0].removesuffix("hash")):
            found.append(waiting)
            waiting = None
        if label in ("Model", "LoRA"):
            if waiting:
                found.append(waiting)
            fingerprint = prints.get(key(label, value))
            waiting = (label + " hash", fingerprint) if fingerprint else None
        found.append((label, value))
    return found + [waiting] if waiting else found


def _with_missing(rows, others):
    """ComfyUI's settings, with the model, seed and size from a save node's text (others) when ComfyUI's data doesn't show
    them: they can come from a node that Kexvyn doesn't know. What ComfyUI's data does show is never replaced."""
    there = {label for label, _value in rows}
    extra = [row for row in others if row[0] in ("Model", "Seed") and row[0] not in there]
    size = [row for row in others if row[0] == "Size" and "Size" not in there]
    at = max((i + 1 for i, (label, _value) in enumerate(rows) if label.split(" ")[0] in ("LoRA", "Model")), default=0)
    return rows[:at] + extra + rows[at:] + size


def read(path):
    """(positive prompt, negative prompt, [(setting, value), ...]), empty where nothing was found."""
    return read_all(path)[:3]


def read_quickly(path):
    """What read() gives for a picture from Automatic1111, Forge or Civitai, or None. Only the picture's headers are
    read, so it is quick enough for many files."""
    return parameters.find(parameters.texts(path))


def read_all(path):
    """What read() gives, and then ComfyUI's own data as {"workflow": as drawn, "prompt": as it ran}, with only those
    that are in the file."""
    tags = [text for text in parameters.texts(path) if text] or _tags(path)
    prompt, workflow = _find_graphs(tags)
    if prompt is None and workflow is None:
        for text in _raw(path):
            prompt, workflow = _find_graphs([text])
            if prompt or workflow:
                break
    rows, positives, negatives = _settings_from_prompt(prompt) if prompt else ([], [], [])
    if workflow and not positives:
        drawn_rows, positives, drawn_negatives = _settings_from_workflow(workflow)
        rows, negatives = rows or drawn_rows, negatives or drawn_negatives
    if found := parameters.find(tags):
        # written by one of ComfyUI's save nodes: these are the prompts that it was given. A text that Forge signed can be
        # left from before the picture went through ComfyUI, so then ComfyUI's own data goes first
        by_save_node = (prompt or workflow) and dict(found[2]).get("Version", "ComfyUI").startswith("ComfyUI")
        if by_save_node:
            positives = [found[0]] if found[0] else positives
            negatives = [found[1]] if found[1] else negatives
            rows = _with_missing(rows, found[2])
        if by_save_node or positives:
            rows = _with_fingerprints(rows, found[2])
        else:  # not ComfyUI's, or no prompt was found in its data
            positives, negatives, rows = [found[0]], [found[1]], found[2]
    graphs = {name: graph for name, graph in (("workflow", workflow), ("prompt", prompt)) if graph}
    return "\n\n".join(positives), "\n\n".join(negatives), rows, graphs
