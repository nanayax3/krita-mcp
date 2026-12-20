"""Layer operations on the active document, run on Krita's main thread."""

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

    if layer_ids != list(by_id):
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

    return {"status": "ok", "layer_ids": layer_ids}
