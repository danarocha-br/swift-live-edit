"""The property set per element kind (slice 7 step 5; map #7).

Every selected view offers a fixed set of rows for its **element kind**, whether or not its code sets them yet: the kind's
own rows, then Padding, Width, Height and Background on every kind; the rest sit behind "More". Rows go in the panel's
Text, Layout and Appearance groups.

`prop_of(leaf)` says which row a value leaf of the generator's `fields` answer belongs to, so a leaf already on the line is
that row's value. A font modifier's call (`typeStyle(.display, FontSize.displayS, weight: …, lineHeight: …)`) counts as the
font: `font_args` maps its arguments to the Text rows by type and label (#7 §1).
"""
from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class Prop:
    label: str
    group: str  # Text, Layout, Appearance
    env: str | None = None  # the environment key the runtime taps for it (step 3), when it is inherited
    family: str | None = None  # the token family its values come from, when there is one


PROPS: dict[str, Prop] = {
    # Text (#7 §3)
    "font": Prop("Font", "Text", env="font", family="fontHelper"),
    "size": Prop("Size", "Text", env="font", family="fontSize"),
    "weight": Prop("Weight", "Text", env="font", family="weight"),
    "colour": Prop("Colour", "Appearance", env="foreground", family="colour"),
    "lineHeight": Prop("Line height", "Text"),
    "lineSpacing": Prop("Line spacing", "Text", env="lineSpacing"),
    "alignment": Prop("Alignment", "Text", env="multilineTextAlignment"),
    "lineLimit": Prop("Line limit", "Text"),
    "tracking": Prop("Letter spacing", "Text"),
    "design": Prop("Design", "Text", family="design"),
    "italic": Prop("Italic", "Text"),
    "case": Prop("Case", "Text"),
    "truncation": Prop("Truncation", "Text"),
    "shrink": Prop("Shrink to fit", "Text"),
    # Image/Symbol (#7 §4)
    "renderingMode": Prop("Rendering", "Appearance"),
    "variant": Prop("Variant", "Appearance"),
    "fit": Prop("Fit", "Layout"),
    # Stack
    "gap": Prop("Gap", "Layout", family="spacing"),
    "stackAlignment": Prop("Alignment", "Layout"),
    # Shape
    "radius": Prop("Radius", "Appearance", family="radius"),
    "fill": Prop("Fill", "Appearance", family="colour"),
    "stroke": Prop("Stroke", "Appearance", family="colour"),
    # Control
    "controlSize": Prop("Control size", "Layout", env="controlSize"),
    "tint": Prop("Tint", "Appearance", family="colour"),
    # Every kind
    "padding": Prop("Padding", "Layout", family="spacing"),
    "width": Prop("Width", "Layout", family="size"),
    "height": Prop("Height", "Layout", family="size"),
    "background": Prop("Background", "Appearance", family="colour"),
    "opacity": Prop("Opacity", "Appearance"),
    "offset": Prop("Offset", "Layout"),
    "shadow": Prop("Shadow", "Appearance"),
    "border": Prop("Border", "Appearance"),
    "clipRadius": Prop("Clip radius", "Appearance", family="radius"),
}

EVERY = ["padding", "width", "height", "background"]
EVERY_MORE = ["opacity", "offset", "shadow", "border", "clipRadius"]

# (always shown, behind "More") per kind; Padding, Width/Height and Background are added to every kind (#7 §4).
KINDS: dict[str, tuple[list[str], list[str]]] = {
    "text": (["font", "size", "weight", "colour", "LINE", "alignment", "lineLimit"],
             ["tracking", "design", "italic", "case", "truncation", "shrink"]),
    "image": (["size", "weight", "colour"], ["renderingMode", "variant", "fit"]),
    "stack": (["gap", "stackAlignment"], []),
    "shape": (["radius", "fill", "stroke"], []),
    # A control's style values (padding, height, radius, fill) are its every-kind rows, reached inside its style (#8).
    "control": (["controlSize", "tint", "font", "colour", "radius"], []),
    "component": ([], []),
    "view": ([], []),
}

TEXT_NAMES = {"Text", "Label", "TextField", "SecureField", "TextEditor"}
IMAGE_NAMES = {"Image", "AsyncImage"}
STACK_NAMES = {"HStack", "VStack", "ZStack", "LazyVStack", "LazyHStack", "LazyVGrid", "LazyHGrid", "Grid", "GridRow"}
SHAPE_NAMES = {"Circle", "Capsule", "Rectangle", "RoundedRectangle", "Ellipse", "UnevenRoundedRectangle", "Path",
               "ContainerRelativeShape"}
CONTROL_NAMES = {"Button", "Toggle", "Picker", "Slider", "Stepper", "Menu", "Link", "DatePicker", "ColorPicker"}
SWIFTUI_OTHER = {"ForEach", "ScrollView", "ScrollViewReader", "GeometryReader", "ViewThatFits", "TimelineView", "AnyView",
                 "EmptyView", "Spacer", "Divider", "List", "Section", "Form", "Color", "Canvas", "NavigationStack", "TabView",
                 "ProgressView", "Gauge", "ControlGroup", "LabeledContent", "Group"}


def kind_of(name: str | None) -> str:
    """The element kind of a selected view, from its view's name (the manifest's `name`, the generator's `name`)."""
    base = (name or "").split("<")[0].split("(")[0].strip()
    if base in TEXT_NAMES:
        return "text"
    if base in IMAGE_NAMES:
        return "image"
    if base in STACK_NAMES:
        return "stack"
    if base in SHAPE_NAMES:
        return "shape"
    if base in CONTROL_NAMES:
        return "control"
    if base[:1].isupper() and base not in SWIFTUI_OTHER:
        return "component"
    return "view"


def name_lists() -> dict:
    """Slice 8 step 4 (#21 §2): the lists `kind_of` reads, for the page, which applies the same rule to every layer row's
    name and draws its kind's glyph (`kindOf` in page.js; test_page_8 checks the two agree)."""
    return {"text": sorted(TEXT_NAMES), "image": sorted(IMAGE_NAMES), "stack": sorted(STACK_NAMES),
            "shape": sorted(SHAPE_NAMES), "control": sorted(CONTROL_NAMES), "other": sorted(SWIFTUI_OTHER)}


def props_for(kind: str, line_prop: str = "lineSpacing") -> list[tuple[str, bool]]:
    """The kind's rows in order, each with whether it sits behind "More". `line_prop` is "lineHeight" where the code takes a
    line height (a font modifier's `lineHeight:`, or `.lineHeight` on macOS 26+), else "lineSpacing" (#7 §2)."""
    always, more = KINDS.get(kind, KINDS["view"])
    always = [line_prop if p == "LINE" else p for p in always]
    out = [(p, False) for p in always] + [(p, False) for p in EVERY if p not in always]
    out += [(p, True) for p in more] + [(p, True) for p in EVERY_MORE if p not in always and p not in more]
    return out


# A modifier's leaf → its row. (modifier, argument label or None, family or None) are tried most specific first.
_MODIFIER_PROPS = {
    "fontWeight": "weight", "fontDesign": "design", "italic": "italic", "textCase": "case", "truncationMode": "truncation",
    "minimumScaleFactor": "shrink", "tracking": "tracking", "kerning": "tracking", "foregroundStyle": "colour",
    "foregroundColor": "colour", "lineSpacing": "lineSpacing", "lineHeight": "lineHeight",
    "multilineTextAlignment": "alignment", "lineLimit": "lineLimit", "padding": "padding", "background": "background",
    "opacity": "opacity", "offset": "offset", "shadow": "shadow", "border": "border", "cornerRadius": "clipRadius",
    "tint": "tint", "controlSize": "controlSize", "fill": "fill", "stroke": "stroke", "strokeBorder": "stroke",
    "symbolRenderingMode": "renderingMode", "symbolVariant": "variant", "aspectRatio": "fit", "scaledToFit": "fit",
    "scaledToFill": "fit", "imageScale": "size",
}
_FRAME_PROPS = {"width": "width", "minWidth": "width", "maxWidth": "width", "idealWidth": "width",
                "height": "height", "minHeight": "height", "maxHeight": "height", "idealHeight": "height"}
_FONT_FAMILIES = {"fontSize": "size", "weight": "weight", "fontHelper": "font", "textStyle": "font", "design": "design"}


def prop_of(leaf: dict, kind: str | None = None) -> str | None:
    """The row a value leaf on the selection's line belongs to, or None (an init argument of a component, the text itself)."""
    mod, label, fam = leaf.get("modifier") or "", leaf.get("label"), leaf.get("family")
    if mod == "font":
        return _FONT_FAMILIES.get(fam or "", "font")
    if mod == "frame":
        return _FRAME_PROPS.get(label or "")
    if mod in STACK_NAMES:
        return {"spacing": "gap", "alignment": "stackAlignment"}.get(label or "")
    if mod in SHAPE_NAMES:
        return "radius" if label == "cornerRadius" else None
    if mod == "clipShape":
        return "clipRadius"
    if mod == "offset":
        return "offset"
    if mod == "background" and label in ("in", "cornerRadius", "style"):
        return None  # the shape the fill takes, not the fill

    if mod in _MODIFIER_PROPS:
        p = _MODIFIER_PROPS[mod]
        if p == "colour" and kind == "shape":
            return "fill"
        return p
    return None


def font_args(params: list[dict], leaves: list[dict], call: str) -> dict[str, list[dict]]:
    """A font modifier's call on the line (`call`, e.g. "typeStyle"), its argument leaves mapped to the Text rows by type
    and label (#7 §1): a role enum → Font, a size (`CGFloat`, unlabelled or `size:`) → Size, `weight:` → Weight,
    `lineHeight:` → Line height. Arguments are matched to parameters by label, the unlabelled ones in order."""
    args = [lf for lf in leaves if lf.get("modifier") == call]
    # One argument can be several leaves (a ternary's two branches): group them by the argument index in the leaf id.
    by_index: dict[int, list[dict]] = {}
    for lf in args:
        try:
            i = int(str(lf["id"]).split(".")[2].split("/")[0].split("#")[0])
        except (IndexError, ValueError):
            continue
        by_index.setdefault(i, []).append(lf)
    unlabelled = [p for p in params if not p.get("label")]
    out: dict[str, list[dict]] = {}
    u = 0
    for i in sorted(by_index):
        group = by_index[i]
        label = group[0].get("label")
        if label:
            p = next((p for p in params if p.get("label") == label), None)
        else:
            p = unlabelled[u] if u < len(unlabelled) else None
            u += 1
        if p is None:
            continue
        prop = font_param_prop(p)
        if prop:
            out.setdefault(prop, []).extend(group)
    return out


def font_param_prop(p: dict) -> str | None:
    """A font modifier's parameter → its Text row, by label first, then by type."""
    label, name, typ = (p.get("label") or ""), (p.get("name") or ""), (p.get("type") or "").replace(" ", "")
    words = {label.lower(), name.lower()}
    if words & {"lineheight", "line"}:
        return "lineHeight"
    if words & {"weight"} or typ in ("Font.Weight", "Weight"):
        return "weight"
    if words & {"size", "fontsize", "points"} or typ in ("CGFloat", "Double", "Float", "Int"):
        return "size"
    if words & {"design"} or typ == "Font.Design":
        return "design"
    if typ and typ[0].isupper():
        return "font"  # a role enum (`FontRole`): its cases are the Font row's list
    return None


def takes_line_height(params: list[dict]) -> bool:
    return any(font_param_prop(p) == "lineHeight" for p in params)
