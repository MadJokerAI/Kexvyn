"""Where the prompts and the seed are typed in a ComfyUI workflow, and a copy of the workflow with others filled in.

A place is (the node's id, the name of the input), as in the workflow that ran: {"48": {"inputs": {"value": "a fox"}}}.
A place is only given when there is no doubt about it, else a sentence that says why not. Nothing is ever guessed.
"""
import copy
from dataclasses import dataclass, field

from . import comfy

TEXTS = ("text", "text_g", "text_l", "prompt", "string", "value")  # inputs a prompt is typed in
SEEDS = ("seed", "noise_seed")


@dataclass
class Box:
    """A prompt or the seed: what it is now, and where. No places: it can't be changed, and problem says why."""
    value: object = ""
    places: list = field(default_factory=list)
    problem: str = ""


def _nodes(graph):
    return {str(name): node for name, node in graph.items()
            if isinstance(node, dict) and isinstance(node.get("inputs"), dict)}


def _in_use(nodes):
    """The ids of the nodes whose result goes into another node."""
    return {comfy._link_id(value) for node in nodes.values() for value in node["inputs"].values()} - {None}


def _find_text(nodes, texts, side):
    """The box of a prompt. texts: what comfy.read() finds for this side, "positive" or "negative"."""
    if not texts:
        return Box(problem=f"No {side} prompt found in this workflow.")
    shown = "\n\n".join(texts)
    if len(texts) > 1:
        return Box(shown, problem=f"This {side} prompt is put together from several texts, so it can't be changed here.")
    used = _in_use(nodes)
    places = [(name, key) for name, node in nodes.items() if name in used for key in (*TEXTS, side)
              if isinstance(node["inputs"].get(key), str) and node["inputs"][key].strip() == shown]
    if len({name for name, _key in places}) != 1:  # one node may have it twice, as text_g and text_l
        return Box(shown, problem=f"Kexvyn can't tell for sure which box the {side} prompt belongs in, so it can't be "
                                  "changed here.")
    name, key = places[0]
    return Box(nodes[name]["inputs"][key], places)


def _find_empty_negative(nodes):
    """The box for a negative prompt that was left empty: the one text box behind the samplers' negative input."""
    found, seen = set(), set()

    def walk(name):
        if name in seen or name not in nodes:
            return
        seen.add(name)
        inputs = nodes[name]["inputs"]
        if "negative" in inputs:
            keys = ["negative"]
        elif "textencode" in str(nodes[name].get("class_type")).lower():
            keys = [key for key in TEXTS if key in inputs]
        else:
            keys = []
        for key in keys or [key for key in inputs if key != "positive"]:
            if keys and isinstance(inputs[key], str):
                found.add((name, key))
            elif comfy._link_id(inputs[key]):
                walk(comfy._link_id(inputs[key]))

    for node in nodes.values():
        kind = str(node.get("class_type")).lower()
        if "sampler" in kind or "guider" in kind:
            walk(comfy._link_id(node["inputs"].get("negative")))
    if len({name for name, _key in found}) == 1 and not any(nodes[name]["inputs"][key].strip() for name, key in found):
        return Box("", sorted(found))
    return None


def _find_seed(nodes):
    """The seed that steers the whole picture: a seed node first, then the sampler's own. Extra ones, such as a face
    detailer's, are left as they are."""
    used, found = _in_use(nodes), []
    for name, node in nodes.items():
        kind = (str(node.get("class_type")) + comfy._title(node)).lower()
        for key in SEEDS:
            value = node["inputs"].get(key)
            if name in used and isinstance(value, int) and not isinstance(value, bool):
                rank = 0 if "seed" in kind else 1 if "sampler" in kind or "noise" in kind else 2
                if node["inputs"].get("add_noise") in ("disable", False):
                    rank = 3  # a second pass that goes on with the first one's noise: its seed does nothing
                found.append((rank, name, key, value))
    if not found:
        return Box(None, problem="This workflow has no seed that Kexvyn can change.")
    _rank, name, key, value = min(found, key=lambda entry: entry[0])
    return Box(value, [(name, key)])


def find(graph):
    """(positive, negative, seed) of a workflow that ran, each a Box."""
    nodes = _nodes(graph)
    _rows, positives, negatives = comfy._settings_from_prompt(nodes)
    positive = _find_text(nodes, positives, "positive")
    negative = _find_text(nodes, negatives, "negative") if negatives else (
        _find_empty_negative(nodes) or _find_text(nodes, [], "negative"))
    if set(positive.places) & set(negative.places):  # one box for both
        negative = Box(negative.value, problem="This workflow has no negative prompt of its own.")
    return positive, negative, _find_seed(nodes)


def _drawn_nodes(workflow, name):
    """The node in the workflow as drawn, and for one inside a subgraph ("376:40") the subgraph's own node too."""
    inside = (workflow.get("definitions") or {}).get("subgraphs") or []
    level, found = workflow, []
    for part in name.split(":"):
        node = next((node for node in level.get("nodes") or [] if str(node.get("id")) == part), None)
        if node is None:
            break
        found.append(node)
        level = next((graph for graph in inside if graph.get("id") == node.get("type")), {})
    return found


def _same(one, other):
    if isinstance(one, str) and isinstance(other, str):
        return one.strip() == other.strip()
    return type(one) is type(other) and one == other


def fill(graphs, changes):
    """A copy of comfy.read_all()'s graphs with other values. changes: [(Box, new value)].
    Returns them and whether the workflow as drawn could follow, so that it shows the new values too."""
    graphs = copy.deepcopy(graphs)
    drawn, follows = graphs.get("workflow"), True
    for box, new in changes:
        for name, key in box.places:
            graphs["prompt"][name]["inputs"][key] = new
            done = False
            for node in _drawn_nodes(drawn, name) if drawn else []:
                values = node.get("widgets_values")
                for at in list(values) if isinstance(values, dict) else range(len(values or [])):
                    if _same(values[at], box.value):
                        values[at], done = new, True
            follows = follows and done
    for node in graphs["prompt"].values():
        if isinstance(node, dict):
            node.pop("is_changed", None)  # ComfyUI's own note from the last time
    return graphs, follows or not drawn
