"""Layer operations on the active document, run on Krita's main thread."""

from pathlib import Path

from krita import Krita
from PyQt5.QtCore import QUuid


def _layer_id(node):
    return node.uniqueId().toString().strip("{}")


def _is_layer(node):
    # Masks and Krita's internal reference images stay in their existing slots.
    kind = node.type()
    return kind.endswith("layer") and kind != "referenceimageslayer"


def _parent(doc, group_id, *, editing=False):
    if not doc:
        raise ValueError("No active document")
    if group_id is None:
        return doc.rootNode()

    group = doc.nodeByUniqueID(QUuid(group_id))
    if not group or group.type() != "grouplayer":
        raise ValueError("Group not found. Use krita_list_layers to get a group ID.")
    if editing:
        node = group
        while node:
            if node.locked():
                raise ValueError("Cannot edit a locked group")
            node = node.parentNode()
    return group


def list_layers(doc, group_id=None):
    """List direct children in the same order as the Layers docker."""
    parent = _parent(doc, group_id)
    active = doc.activeNode()
    layers = [
        {
            "id": _layer_id(node),
            "name": node.name(),
            "type": node.type(),
            "active": node == active,
            "visible": node.visible(),
            "locked": node.locked(),
        }
        for node in reversed(parent.childNodes()) if _is_layer(node)
    ]
    return {"status": "ok", "layers": layers}


def _color_space(doc):
    return doc.colorModel(), doc.colorDepth(), doc.colorProfile()


def _copy_pixels(source, layer, x, y):
    # Keep temporary buffers around one megapixel, even on large canvases.
    width, height = source.width(), source.height()
    if width <= 0 or height <= 0:
        raise ValueError("Image has no pixels")
    rows = max(1, 1024 * 1024 // width)
    for top in range(0, height, rows):
        count = min(rows, height - top)
        pixels = source.pixelData(0, top, width, count)
        if not layer.setPixelData(pixels, x, y + top, width, count):
            raise RuntimeError("Could not copy image pixels")
    return width, height


def import_layer(doc, path=None, name=None, x=0, y=0, group_id=None):
    """Copy the visible composite of a file into a new, editable paint layer."""
    parent = _parent(doc, group_id, editing=True)
    if not isinstance(path, str) or not path:
        raise ValueError("No path specified")
    image = Path(path)
    if not image.is_absolute() or image.as_posix().startswith("//"):
        raise ValueError("Provide an absolute local image path on the Krita machine")
    if not image.is_file():
        raise ValueError(f"File not found: {path}")
    if name is None:
        name = image.stem
    if not isinstance(name, str) or not name.strip():
        raise ValueError("Layer name must be a non-empty string")
    if type(x) is not int or type(y) is not int:
        raise ValueError("x and y must be integer pixel coordinates")

    # Open without a view or import dialogs. Only convert the temporary copy.
    app = Krita.instance()
    batch = app.batchmode()
    try:
        app.setBatchmode(True)
        source = app.openDocument(image.as_posix())
    finally:
        app.setBatchmode(batch)
    if not source:
        raise ValueError(f"Could not open image: {path}")

    try:
        source.waitForDone()
        target = _color_space(doc)
        if _color_space(source) != target and not source.setColorSpace(*target):
            raise RuntimeError("Could not convert image to the document color space")
        source.refreshProjection()
        layer = doc.createNode(name, "paintlayer")
        if not layer:
            raise RuntimeError("Could not create paint layer")
        width, height = _copy_pixels(source, layer, x, y)
    finally:
        source.close()

    # Attach only after the entire copy succeeds.
    if not parent.addChildNode(layer, None):
        raise RuntimeError("Could not add the imported layer")
    doc.setActiveNode(layer)
    doc.refreshProjection()
    return {
        "status": "ok", "id": _layer_id(layer), "name": name,
        "width": width, "height": height, "x": x, "y": y
    }


def reorder_layers(doc, layer_ids, group_id=None):
    """Apply a complete top-to-bottom permutation of one group's layers."""
    parent = _parent(doc, group_id, editing=True)
    if not isinstance(layer_ids, list) or not all(isinstance(i, str) for i in layer_ids):
        raise ValueError("layer_ids must be a list of layer IDs")

    doc.waitForDone()
    original = parent.childNodes()
    by_id = {_layer_id(n): n for n in reversed(original) if _is_layer(n)}
    if len(layer_ids) != len(by_id) or set(layer_ids) != by_id.keys():
        raise ValueError("Include every layer ID from krita_list_layers for this group exactly once")

    previous = list(by_id)
    if layer_ids != previous:
        # Krita expects bottom-to-top children, including any non-layer nodes.
        ordered = (by_id[i] for i in reversed(layer_ids))
        children = [next(ordered) if _is_layer(n) else n for n in original]
        active = doc.activeNode()
        try:
            parent.setChildNodes(children)
            if parent.childNodes() != children:
                raise RuntimeError("Krita could not apply the layer order")
        except Exception:
            parent.setChildNodes(original)
            raise
        finally:
            if active:
                doc.setActiveNode(active)
            doc.refreshProjection()
        # setChildNodes does not mark the document as modified.
        doc.setModified(True)

    return {"status": "ok", "layer_ids": layer_ids, "previous_layer_ids": previous}
