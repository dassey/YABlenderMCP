"""Shared helpers for handlers."""

import os

import bpy
import mathutils

# View/projection matrices of the last viewport screenshot (used to pick objects at a pixel).
LAST_VIEW = {}


def get_object(name: str):
    obj = bpy.data.objects.get(name)
    if obj is None:
        names = list(bpy.data.objects.keys())
        exact = [n for n in names if n.lower() == str(name).lower()]
        if len(exact) == 1:
            return bpy.data.objects[exact[0]]
        import difflib
        close = difflib.get_close_matches(str(name), names, n=5, cutoff=0.5)
        raise ValueError(f"Object '{name}' not found" + (f". Did you mean: {', '.join(close)}?" if close else ""))
    return obj


def get_mesh_object(name: str):
    obj = get_object(name)
    if obj.type != "MESH":
        raise ValueError(f"Object '{name}' is not a mesh (type: {obj.type})")
    return obj


def rounded(values, ndigits: int = 4) -> list:
    return [round(float(v), ndigits) for v in values]


def world_bbox(objects) -> tuple:
    """World-space axis-aligned bounding box (min, max) over one or more objects."""
    corners = []
    for obj in objects:
        corners.extend(obj.matrix_world @ mathutils.Vector(c) for c in obj.bound_box)
    if not corners:
        raise ValueError("No objects to measure")
    lo = mathutils.Vector([min(c[i] for c in corners) for i in range(3)])
    hi = mathutils.Vector([max(c[i] for c in corners) for i in range(3)])
    return lo, hi


def view3d_context() -> dict:
    """Context override for the largest 3D Viewport (window, screen, area, region)."""
    best = None
    for window in bpy.context.window_manager.windows:
        for area in window.screen.areas:
            if area.type == "VIEW_3D" and (best is None or area.width * area.height > best[1].width * best[1].height):
                best = (window, area)
    if best is None:
        raise RuntimeError("No 3D Viewport found (Blender must run with its UI, not in background mode)")
    window, area = best
    region = next(r for r in area.regions if r.type == "WINDOW")
    return {"window": window, "screen": window.screen, "area": area, "region": region}


def object_mode():
    """Leave edit/sculpt/paint modes so data-level edits are not overwritten."""
    obj = bpy.context.view_layer.objects.active
    if obj is not None and obj.mode != "OBJECT":
        bpy.ops.object.mode_set(mode="OBJECT")


def select_only(objects, active=None):
    for o in bpy.context.view_layer.objects:
        o.select_set(False)
    for o in objects:
        o.select_set(True)
    bpy.context.view_layer.objects.active = active or (objects[0] if objects else None)


def unit_scale_to_mm() -> float:
    """Factor converting Blender units to millimeters for the current scene."""
    return bpy.context.scene.unit_settings.scale_length * 1000.0


def has_operator(op) -> bool:
    """Does this Blender version have the operator? (bpy.ops hands out any name.)"""
    try:
        op.get_rna_type()
        return True
    except KeyError:
        return False


def is_splat(obj) -> bool:
    """A 3D Gaussian splat (a point cloud type since Blender 5.3)."""
    return obj.type == "POINTCLOUD" and getattr(obj.data, "type", "") == "GAUSSIAN_SPLAT"


_ID_COLLECTIONS = {"Object": "objects", "Material": "materials", "Collection": "collections", "Image": "images",
                   "Texture": "textures", "NodeTree": "node_groups", "GeometryNodeTree": "node_groups",
                   "CompositorNodeTree": "node_groups", "VectorFont": "fonts", "Sound": "sounds", "Scene": "scenes",
                   "Text": "texts", "Mask": "masks"}


def resolve_id(prop, value):
    """Turn a data-block name into the data-block a pointer property expects."""
    if not isinstance(value, str) or prop.type != "POINTER":
        return value
    kind = prop.fixed_type.identifier
    if not value:
        return None
    if kind == "Object":
        return get_object(value)
    if kind not in _ID_COLLECTIONS:
        return value
    block = getattr(bpy.data, _ID_COLLECTIONS[kind]).get(value)
    if block is None:
        raise ValueError(f"{kind} '{value}' not found")
    return block


# Inputs of a node group used by a Geometry Nodes modifier or a compositor effect. Blender 5.2 replaced the
# custom properties (mod["Socket_2"]) with mod.properties.inputs.Socket_2.value.

def _group_sockets(owner):
    if owner.node_group is None:
        return []
    return [i for i in owner.node_group.interface.items_tree
            if i.item_type == "SOCKET" and i.in_out == "INPUT" and i.socket_type != "NodeSocketGeometry"]


def _input_struct(owner, socket):
    """The Blender 5.2+ property group of one input, or None (older Blender, or an input without a value)."""
    return getattr(getattr(getattr(owner, "properties", None), "inputs", None), socket.identifier, None)


def group_inputs(owner) -> list:
    """Name, identifier, type and current value of every node group input."""
    result = []
    for socket in _group_sockets(owner):
        entry = {"name": socket.name, "identifier": socket.identifier,
                 "type": socket.socket_type.removeprefix("NodeSocket")}
        if hasattr(owner, "properties"):
            data = _input_struct(owner, socket)
            if data is None or not hasattr(data, "value"):
                continue
            value = data.value
            if getattr(data, "type", "") == "ATTRIBUTE":
                entry["attribute"] = data.attribute_name
        else:
            value = owner.get(socket.identifier)
            if socket.socket_type == "NodeSocketMenu":
                value = next((i[1] for i in _old_menu_items(owner, socket) if i[4] == value), value)
            if owner.get(f"{socket.identifier}_use_attribute"):
                entry["attribute"] = owner.get(f"{socket.identifier}_attribute_name")
        if isinstance(value, bpy.types.ID):
            value = value.name
        elif isinstance(value, float):
            value = round(value, 6)
        elif hasattr(value, "__len__") and not isinstance(value, str):
            value = [round(v, 6) if isinstance(v, float) else v for v in value]
        entry["value"] = value
        result.append(entry)
    return result


def _old_menu_items(owner, socket):
    return owner.id_properties_ui(socket.identifier).as_dict().get("items") or []


def _old_input_value(owner, socket, value):
    """Blender 5.1 keeps inputs as custom properties, which must get exactly the socket's type."""
    kind = socket.socket_type
    current = owner.get(socket.identifier)
    for name in ("Object", "Material", "Collection", "Image"):
        if kind == f"NodeSocket{name}" and isinstance(value, str):
            if not value:
                return None
            return get_object(value) if name == "Object" else resolve_id(socket.bl_rna.properties["default_value"], value)
    if kind.startswith("NodeSocketFloat"):
        return float(value)
    if kind.startswith("NodeSocketInt"):
        return int(value)
    if kind == "NodeSocketBool":
        return bool(value)
    if current is not None and hasattr(current, "__len__") and not isinstance(current, str):
        if not isinstance(value, (list, tuple)) or len(value) != len(current):
            raise ValueError(f"'{socket.name}' needs a list of {len(current)} numbers")
        return [float(v) for v in value]
    if kind == "NodeSocketMenu" and isinstance(value, str):
        items = _old_menu_items(owner, socket)
        numbers = {i[1]: i[4] for i in items} | {i[0]: i[4] for i in items}
        if value not in numbers:
            raise ValueError(f"'{value}' is not an option of '{socket.name}'. Valid: {', '.join(i[1] for i in items)}")
        return numbers[value]
    return value


def set_group_input(owner, key: str, value):
    """Set a node group input by name or identifier; {"attribute": "name"} reads it from an attribute."""
    sockets = _group_sockets(owner)
    found = [s for s in sockets if s.identifier == key] or [s for s in sockets if s.name == key]
    if not found:
        raise KeyError(key)
    if len(found) > 1:
        raise ValueError(f"Several inputs are called '{key}'; use the identifier: "
                         f"{', '.join(s.identifier for s in found)}")
    socket = found[0]
    attribute = value.get("attribute") if isinstance(value, dict) else None
    if isinstance(value, dict) and not attribute:
        raise ValueError('Pass a value, or {"attribute": "name"}')
    if not hasattr(owner, "properties"):
        ident = socket.identifier
        if attribute:
            owner[f"{ident}_use_attribute"] = True
            owner[f"{ident}_attribute_name"] = attribute
            return
        owner[ident] = _old_input_value(owner, socket, value)
        if f"{ident}_use_attribute" in owner:
            owner[f"{ident}_use_attribute"] = False
        return
    data = _input_struct(owner, socket)
    if data is None or not hasattr(data, "value"):
        raise ValueError(f"'{socket.name}' ({socket.socket_type}) has no value that can be set")
    if attribute:
        if "attribute_name" not in data.bl_rna.properties:
            raise ValueError(f"'{socket.name}' can't read an attribute")
        data.type = "ATTRIBUTE"
        data.attribute_name = attribute
        return
    prop = data.bl_rna.properties["value"]
    if prop.type == "INT" and isinstance(value, float) and value.is_integer():
        value = int(value)
    data.value = resolve_id(prop, value)
    if getattr(data, "type", "") == "ATTRIBUTE":
        data.type = "VALUE"


def _addon_prefs():
    addon = bpy.context.preferences.addons.get(__package__.split(".")[0])
    return addon.preferences if addon else None


def allowed_folders() -> list:
    """The add-on's "Allowed folders" preference (empty: the file tools may use any folder)."""
    prefs = _addon_prefs()
    text = getattr(prefs, "allowed_folders", "") if prefs else ""
    return [os.path.normcase(os.path.realpath(bpy.path.abspath(os.path.expandvars(os.path.expanduser(p.strip())))))
            for p in text.split(";") if p.strip()]


def check_path(path: str) -> str:
    """Refuse a path outside the allowed folders. Python code (execute_blender_code) is not limited by this."""
    folders = allowed_folders()
    if not folders or not path:
        return path
    real = os.path.normcase(os.path.realpath(bpy.path.abspath(path)))
    for folder in folders:
        try:
            if os.path.commonpath([real, folder]) == folder:
                return path
        except ValueError:  # different drives on Windows
            continue
    raise PermissionError(f"'{path}' is outside the allowed folders ({'; '.join(folders)}). "
                          "Change them in the YABlenderMCP add-on preferences.")
