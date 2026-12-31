"""Conservative single-material routing and CPU triplanar PBR atlas baking.

Routing imports only the standard library, so the Pixie UI need not load the
optional ML runtime. The worker shares the final V3 UV, aligned high mesh and
normal baker with the unique-texture route. No generative Albedo is needed.
"""
from pathlib import Path
import re
import unicodedata


def _pattern(s):
    return re.compile(r"(?<!\w)(?:" + s + r")(?!\w)")


# Material vocabulary is deliberately narrow; unrecognized and mixed surfaces
# fall back to the full unique-color route rather than guessing.
_MATERIALS = {
    "stone": _pattern(r"stone|rock|granite|marble|limestone|sandstone|basalt|slate|travertine|камен\w*|камень|гранит\w*|мрамор\w*|известняк\w*|песчаник\w*"),
    "concrete": _pattern(r"concrete|cement|concrete-like|бетон\w*|цемент\w*"),
    "wood": _pattern(r"wood(?:en)?|timber|oak|pine|walnut|birch|beech|maple|cedar|teak|дерев\w*|древесин\w*|дуб\w*|сосн\w*|орех\w*|берез\w*|берёз\w*"),
    "metal": _pattern(r"metal(?:lic)?|steel|iron|copper|bronze|brass|aluminium|aluminum|gold(?:en)?|silver|titanium|zinc|rust(?:y|ed)?|oxidized|металл\w*|сталь\w*|стал[ьи]\w*|желез\w*|медь\w*|медн\w*|бронз\w*|латун\w*|алюмини\w*|золот\w*|серебр\w*|титан\w*|цинк\w*|ржав\w*"),
    "clay": _pattern(r"clay|ceramic|terracotta|porcelain|brick|глин\w*|керами\w*|терракот\w*|фарфор\w*|кирпич\w*"),
    "plaster": _pattern(r"plaster|gypsum|stucco|гипс\w*|штукатур\w*"),
    "plastic": _pattern(r"plastic|resin|pvc|пластик\w*|пластмасс\w*|смол\w*"),
    "rubber": _pattern(r"rubber|резин\w*"),
}

# A metal can be described as 'rusty steel' without being a mixed-material
# object. Distinct named metals, wood species, stone species etc are rejected.
_SUBTYPES = (
    (_pattern(r"steel|iron|сталь\w*|стал[ьи]\w*|желез\w*"),
     _pattern(r"copper|медь\w*|медн\w*"), _pattern(r"bronze|бронз\w*"),
     _pattern(r"brass|латун\w*"), _pattern(r"aluminium|aluminum|алюмини\w*"),
     _pattern(r"gold(?:en)?|золот\w*"), _pattern(r"silver|серебр\w*"), _pattern(r"titanium|титан\w*"), _pattern(r"zinc|цинк\w*")),
    tuple(_pattern(s) for s in (r"oak|дуб\w*", r"pine|сосн\w*", r"walnut|орех\w*",
                                r"birch|берез\w*|берёз\w*", r"beech", r"maple", r"cedar", r"teak")),
    tuple(_pattern(s) for s in (r"granite|гранит\w*", r"marble|мрамор\w*", r"limestone|известняк\w*",
                                r"sandstone|песчаник\w*", r"basalt", r"slate", r"travertine")),
)

_UNIFORM = _pattern(r"uniform(?:ly)?|homogeneous|single material|one material|same material|all surfaces|"
                    r"entire surface|entirely|throughout|whole surface|one finish|solid material|monolithic|"
                    r"однородн\w*|однотон\w*|цельн\w*|монолит\w*|один материал|из одного материала|"
                    r"по всей поверхности|вся поверхность|весь объект|единый материал|полностью из")

_SIMPLE_OBJECT = _pattern(r"statue|sculpture|bust|monolith|boulder|rock|stone|block|slab|plank|beam|log|"
                          r"pipe|tube|rod|pillar|column|pedestal|obelisk|brick|paving stone|pot|bowl|tile|"
                          r"стату\w*|скульптур\w*|бюст\w*|монолит\w*|валун\w*|камень|блок\w*|плит\w*|доск\w*|"
                          r"брус\w*|балк\w*|бревн\w*|брёвн\w*|труб\w*|стерж\w*|колонн\w*|столб\w*|"
                          r"постамент\w*|обелиск\w*|кирпич\w*|горш\w*|чаш\w*")

# No unique placement, multiple finishes, glossy/transmissive/glowing materials
# or complex types. These decisions are conservative even if optional tile was
# requested by the calling LLM. A material image reference always remains unique.
_DENY = _pattern(r"logo\w*|lettering|text|numbers?|inscription\w*|writing|decals?|labels?|stickers?|"
                 r"emblems?|badges?|symbols?|signage|printed|typography|graphic\w*|mural|inlay\w*|"
                 r"unique pattern|specific pattern|localized pattern|painted design|painted drawing|"
                 r"multi[- ]?material|multiple materials|mixed materials|separate materials|various materials|"
                 r"multicolou?r\w*|two[- ]?tone|contrasting|different colou?rs|color blocking|"
                 r"glass|transparent|translucent|emissive|glowing|light emitting|fabric|cloth|leather|"
                 r"mortar|upholstery|chrome|mirror|"
                 r"car|vehicle|truck|bus|motorcycle|bicycle|aircraft|ship|boat|robot|backpack|bag|"
                 r"clothing|clothes|shirt|jacket|pants|trousers|dress|shoes|boots|sneakers|helmet|"
                 r"character|creature|person|humanoid|face paint|gun|rifle|firearm|weapon|"
                 r"plaque|sofa|bed|upholstered|door handle|"
                 r"логотип\w*|надпис\w*|текст(?!ур)\w*|цифр\w*|букв\w*|маркиров\w*|наклей\w*|декаль\w*|эмблем\w*|"
                 r"разноцвет\w*|разные материалы|разных материалов|двухцвет\w*|"
                 r"стекл\w*|прозрачн\w*|светящ\w*|ткан\w*|кож\w*|раствор\w*|обив\w*|хром\w*|зеркал\w*|"
                 r"автомобил\w*|машин\w*|грузовик\w*|транспорт\w*|мотоцикл\w*|самол[её]т\w*|"
                 r"рюкзак\w*|сумк\w*|одежд\w*|рубаш\w*|куртк\w*|ботин\w*|персонаж\w*|робот\w*|"
                 r"кроват\w*|диван\w*|табличк\w*|оружи\w*|винтовк\w*")

# If a surface brief distinguishes physical subparts or says where wear/finish
# should occur, only a unique texture can preserve that placement. Geometry
# descriptions in the object brief may still mention a base, sculpted features,
# holes etc; they alone need not require a separate color map.
_SPATIAL = _pattern(r"top|bottom|front|back|side(?:s)?|edge(?:s)?|corner(?:s)?|handle(?:s)?|knob(?:s)?|"
                    r"rim(?:s)?|trim|base(?! colou?r)|feet|legs|seat|cushion|inset|panel(?:s)?|center|stripe(?:s)?|border(?:s)?|"
                    r"верх\w*|низ\w*|перед\w*|задн\w*|бок\w*|кра[йяю]\w*|угл\w*|ручк\w*|обод\w*|"
                    r"основан\w*|ножк\w*|сидень\w*|подуш\w*|панел\w*|центр\w*|полос\w*|окантов\w*")

_COLORS = tuple(_pattern(s) for s in (
    r"red|crimson|красн\w*", r"blue|син\w*|голуб\w*", r"green|зел[её]н\w*", r"yellow|ж[её]лт\w*",
    r"orange|оранж\w*", r"brown|коричнев\w*", r"white|бел\w*", r"black|ч[её]рн\w*",
    r"gray|grey|сер\w*", r"pink|розов\w*", r"purple|violet|фиолет\w*", r"beige|беж\w*"))


def _normalize(value):
    return unicodedata.normalize("NFKC", str(value or "")).casefold()


def _families(text):
    return {key for key, regex in _MATERIALS.items() if regex.search(text)}


# Only a direct grammatical negation of known deny items is ignored. Do not
# remove arbitrary text after "no" or "without": real positives later in the
# same clause, e.g. "no text but a metal plaque", must still veto.
_NEGATION = re.compile(r"(?<!\w)(?:no|without|free of|без|никаких|никакой|никакого)\s+(?:any\s+)?$")
_NEGATED_LIST_LINK = re.compile(r"\s*(?:,\s*)?(?:or|and|nor|или|и|либо)\s+")


def _positive_deny(text):
    previous_end = -1
    previous_negated = False
    for match in _DENY.finditer(text):
        start, end = match.span()
        negated = bool(_NEGATION.search(text[:start]))
        if previous_negated and _NEGATED_LIST_LINK.fullmatch(text[previous_end:start]):
            negated = True
        if not negated:
            return True
        previous_end, previous_negated = end, negated
    return False


def _semantic_gate(prompt, surface, photo=None, mode="auto"):
    """Return True only for a confidently uniform object, never for a photo.

    ``mode='tile'`` supplies an affirmative material intent from the caller,
    but does not override the ambiguity/complexity checks. ``unique`` always
    opts out; absent/unknown intent is conservative. No additional LLM call.
    """
    if photo or mode not in ("auto", "tile"):
        return False
    p, s = _normalize(prompt), _normalize(surface)
    if not p.strip() or not s.strip():
        return False
    both = p + "\n" + s
    if _positive_deny(both) or _SPATIAL.search(s):
        return False
    families = _families(both)
    if len(families) != 1 or not _families(s):
        return False
    if any(sum(bool(pattern.search(both)) for pattern in group) > 1 for group in _SUBTYPES):
        return False
    if sum(bool(color.search(s)) for color in _COLORS) > 1:
        return False
    return True


def use_fast_path(prompt, surface, photo=None, mode="auto"):
    """Legacy pre-image hint. Actual routing must call assess_reference."""
    return (_semantic_gate(prompt, surface, photo, mode) and
            bool(_UNIFORM.search(_normalize(prompt) + "\n" + _normalize(surface))
                 or _SIMPLE_OBJECT.search(_normalize(prompt))))


def assess_reference(prompt, surface, reference_path, photo=None, mode="auto"):
    """Require both a safe material brief and visual evidence of one surface.

    This is deliberately not a semantic segmentation model. Frontal evidence
    cannot prove what is on the other side. RGB ratios discount smooth neutral
    lighting; coherent material-color regions and strong abrupt value boundaries
    cause abstention. Any failed/ambiguous observation chooses unique.
    """
    def unique(reason, **metrics):
        return dict(route="unique", material_brief=None, confidence=0.0,
                    reason=reason, metrics=metrics)

    if not _semantic_gate(prompt, surface, photo, mode):
        return unique("semantic_veto")
    if len(str(surface)) > 1500:
        return unique("material_brief_too_long")
    try:
        import numpy as np
        from PIL import Image, ImageOps
        from scipy import ndimage as ndi
        with Image.open(reference_path) as source:
            if min(source.size) < 128:
                return unique("reference_too_small")
            rgba = ImageOps.exif_transpose(source).convert("RGBA")
            rgba.thumbnail((256,256), Image.Resampling.LANCZOS)
            pixels = np.asarray(rgba, dtype=np.float32) / 255
        rgb, alpha = pixels[..., :3], pixels[..., 3]
        if np.mean(alpha < .1) >= .05:
            foreground = alpha > .96
        else:
            # FLUX normally produces an isolated object against white. Don't
            # attempt to infer material from an arbitrary unknown background.
            border = np.concatenate((rgb[:4].reshape(-1,3), rgb[-4:].reshape(-1,3),
                                    rgb[:,:4].reshape(-1,3), rgb[:,-4:].reshape(-1,3)))
            bg = np.median(border, axis=0)
            if np.min(bg) < .86 or np.quantile(np.linalg.norm(border-bg, axis=1), .95) > .09:
                return unique("uncertain_background")
            far = np.linalg.norm(rgb-bg, axis=2) > .12
            # Fill enclosed light highlights/surface holes before eroding.
            # The latter can produce abstention but not ignore a contrasting
            # white material against the white background.
            foreground = ndi.binary_fill_holes(far)
        foreground = ndi.binary_opening(foreground, iterations=1)
        labels, count = ndi.label(foreground)
        if not count:
            return unique("no_foreground")
        hist = np.bincount(labels.ravel())[1:]
        mask = labels == (int(np.argmax(hist))+1)
        if hist.max() < .90 * hist.sum():
            return unique("fragmented_foreground")
        if mask.mean() < .12 or mask.mean() > .88:
            return unique("uncertain_foreground", coverage=float(mask.mean()))
        if mask[0].any() or mask[-1].any() or mask[:,0].any() or mask[:,-1].any():
            return unique("clipped_foreground")
        interior = ndi.binary_erosion(mask, iterations=3)
        n = int(interior.sum())
        if n < .75 * mask.sum():
            return unique("thin_or_uncertain_foreground")
        # Smooth within mask, not across the silhouette. Use moderately sized
        # patches rather than individual pixels so grain/speckle isn't treated
        # as another material.
        mass = ndi.gaussian_filter(mask.astype(np.float32), 2)
        smooth = np.stack([ndi.gaussian_filter(rgb[..., c] * mask, 2) /
                           np.maximum(mass, .001) for c in range(3)], axis=-1)
        lum = smooth.mean(axis=2)
        valid = interior & (lum > .09) & (lum < .94)
        if valid.sum() < .90*n:
            return unique("extreme_or_ambiguous_values")
        chroma = smooth / np.maximum(smooth.sum(axis=2, keepdims=True), .001)
        median = np.median(chroma[valid], axis=0)
        delta = np.linalg.norm(chroma-median, axis=2)
        q90 = float(np.quantile(delta[valid], .90))
        q98 = float(np.quantile(delta[valid], .98))
        outlier = valid & (delta > .068)
        regions, _ = ndi.label(outlier)
        hist = np.bincount(regions.ravel())[1:]
        distinct_fraction = float(hist.max()/n) if len(hist) else 0.0
        if q90 > .042 or q98 > .085 or distinct_fraction > .018:
            return unique("contrasting_chromaticity", variation=q90, region=distinct_fraction)
        # A separate white/gray/black material can share chromaticity. Detect
        # sustained, abrupt brightness boundaries, unlike normal smooth shade.
        # This also deliberately abstains for unusually hard cast shadows.
        value = ndi.gaussian_filter(lum * mask, .6) / np.maximum(ndi.gaussian_filter(mask.astype(np.float32),.6),.001)
        local_span = ndi.maximum_filter(value, size=9) - ndi.minimum_filter(value, size=9)
        deep = ndi.binary_erosion(interior, iterations=5)
        if deep.sum() < .5*n:
            return unique("insufficient_material_interior")
        sharp = deep & (local_span > .24)
        edge_fraction = float(sharp.sum()/deep.sum())
        # Long high-contrast boundaries indicate potentially distinct regions.
        regions, _ = ndi.label(ndi.binary_dilation(sharp,iterations=1) & deep)
        hist = np.bincount(regions.ravel())[1:]
        stripe_fraction = float(hist.max()/deep.sum()) if len(hist) else 0.0
        texture_consistent = False
        smooth_shadow_consistent = False
        if edge_fraction > .025 or stripe_fraction > .035:
            # A rough, explicitly uniform mineral may have strong self-shadow
            # discontinuities at carved folds and recesses. Require positive
            # evidence of a shared fine-grain texture in separate bright and
            # dark regions AWAY from those boundaries, rather than waiving the
            # check merely because the semantic brief says "one material".
            # Unknown or smooth grayscale patches remain ambiguous, as do
            # other material classes where a painted panel may mimic shadow.
            family = _families(_normalize(surface))
            uniform = bool(_UNIFORM.search(_normalize(prompt) + "\n" + _normalize(surface)))
            safe = valid & (local_span < .15)
            if family <= {"stone", "concrete", "plaster"} and uniform and safe.sum() >= .4*n:
                raw = rgb.mean(axis=2)
                residual = np.abs(raw - lum) / np.maximum(lum, .10)
                grain = ndi.gaussian_filter(residual * mask, 2) / np.maximum(mass, .001)
                low, high = np.quantile(lum[safe], [.25,.75])
                dark = safe & (lum <= low)
                bright = safe & (lum >= high)
                grain_low = float(np.median(grain[dark]))
                grain_high = float(np.median(grain[bright]))
                texture_consistent = (high-low > .08 and min(grain_low,grain_high) >= .027
                                      and max(grain_low,grain_high) / min(grain_low,grain_high) <= 2.5)
            # Smooth light-colored carved stone does not necessarily have grain.
            # After the semantic and chromaticity gates, allow localized self-shadow
            # if most of the visible surface is bright and low-value pixels are
            # concentrated on gradients/recesses rather than broad flat patches.
            if family <= {"stone", "concrete", "plaster"} and (uniform or _SIMPLE_OBJECT.search(_normalize(prompt))) and safe.sum() >= .4*n:
                dark_q, mid = np.quantile(lum[valid], [.10,.50])
                low_plateau = float((deep & safe & (lum < mid-.16)).sum()/deep.sum())
                smooth_shadow_consistent = (dark_q > .55 and mid > .72 and q90 < .022
                                            and q98 < .045 and low_plateau < .035)
            if not (texture_consistent or smooth_shadow_consistent):
                return unique("hard_value_boundary", edge_fraction=edge_fraction)
        # RGB evidence cannot identify a material chemically; retain the
        # already supplied semantic brief, never invent a material from gray.
        return dict(route="tile", material_brief=str(surface).strip(),
                    confidence=round(float(np.clip(.98 - 3*q90 - edge_fraction, .8,.98)),3),
                    reason=("consistent_grain_across_shading" if texture_consistent else
                            "localized_shadows_on_light_mineral" if smooth_shadow_consistent else
                            "consistent_material_evidence"),
                    metrics=dict(coverage=float(mask.mean()), variation=q90,
                                 chroma_region=distinct_fraction, edge_fraction=edge_fraction))
    except (OSError, ValueError, ImportError, RuntimeError) as exc:
        return unique("reference_analysis_unavailable", error=type(exc).__name__)


def resolve_tile_policy(prompt, surface, policy):
    """Keep explicit caller PBR policy; known mineral/wood/plastic stay dielectric."""
    if policy != "mixed":
        return policy
    families = _families(_normalize(prompt) + "\n" + _normalize(surface))
    if len(families) == 1 and "metal" not in families:
        return "dielectric"
    return "mixed"


def _srgb_decode(rgb):
    import numpy as np
    return np.where(rgb <= .04045, rgb / 12.92, ((rgb + .055) / 1.055) ** 2.4)


def _srgb_encode(rgb):
    import numpy as np
    rgb = np.clip(rgb, 0, 1)
    return np.where(rgb <= .0031308, rgb * 12.92, 1.055 * rgb ** (1 / 2.4) - .055)


def _periodic_sample(image, u, v):
    """Bilinear wrap in both dimensions, centered on texel centers."""
    import numpy as np
    h, w = image.shape[:2]
    x, y = u * w - .5, -v * h - .5
    ix, iy = np.floor(x).astype(np.int64), np.floor(y).astype(np.int64)
    fx, fy = (x - ix)[:, None], (y - iy)[:, None]
    a = image[iy % h, ix % w] * (1-fx) + image[iy % h, (ix+1) % w] * fx
    b = image[(iy+1) % h, ix % w] * (1-fx) + image[(iy+1) % h, (ix+1) % w] * fx
    return a * (1-fy) + b * fy


def sample_triplanar(tile, pos, normals, repeat_m):
    """Sample 5-channel RGB-linear/roughness/metallic tile in local metre space."""
    import numpy as np
    if not np.isfinite(repeat_m) or repeat_m <= 0:
        raise ValueError("Invalid material repeat scale")
    weights = np.abs(normals) ** 6
    den = weights.sum(axis=1, keepdims=True)
    weights = np.divide(weights, den, out=np.full_like(weights, 1/3), where=den > 1e-12)
    value = np.zeros((len(pos), tile.shape[2]), dtype=np.float64)
    for k in range(3):
        u, v = (pos[:, [(k+1)%3, (k+2)%3]] / repeat_m).T
        value += _periodic_sample(tile, u, v) * weights[:, k, None]
    return value


def project_tile(mesh, rgb, rough, metallic, size=2048, repeat_m=None):
    """UV raster only stores final samples; the material itself is triplanar.

    Each sample depends on local 3D position and interpolated final normal, not
    on the island's 2D coordinates. Thus UV splits and atlas chart orientation
    cannot rotate or stretch the repeated material. All PBR channels use the
    exact same position and weights. RGB is blended in linear light.
    """
    import numpy as np
    from scipy.ndimage import distance_transform_edt
    from bake_static import raster, unit
    rgb, rough, metallic = (np.asarray(value) for value in (rgb, rough, metallic))
    if (rgb.ndim != 3 or rgb.shape[2] != 3 or min(rgb.shape[:2]) < 2
            or rough.shape != rgb.shape[:2] or metallic.shape != rgb.shape[:2]):
        raise ValueError("Tile channels must share the same dimensions")
    if not all(np.isfinite(value).all() for value in (rgb, rough, metallic)):
        raise ValueError("Invalid tile values")
    if not 16 <= size <= 4096:
        raise ValueError("Invalid material atlas size")
    if (not len(mesh.faces) or not np.isfinite(mesh.vertices).all()
            or mesh.visual.uv is None or not np.isfinite(mesh.visual.uv).all()):
        raise ValueError("Missing valid final UV geometry")
    # Texture coordinates are authored in metres; keep typical metre-scale tile
    # density but let miniature objects use a bounded, smaller physical repeat.
    if repeat_m is None:
        repeat_m = float(np.clip(max(mesh.extents) * .75, .075, 1.0))
    tile = np.dstack((_srgb_decode(np.clip(rgb, 0, 255).astype(np.float32) / 255),
                      np.clip(rough, 0, 255).astype(np.float32) / 255,
                      np.clip(metallic, 0, 255).astype(np.float32) / 255))
    out = np.zeros((size, size, 5), np.uint8)
    cover = np.zeros((size, size), dtype=bool)
    for ids, w, x, y in raster(mesh.visual.uv, mesh.faces, size):
        if not len(ids):
            continue
        # A large flat face can cover much of a 2K atlas. Keep the
        # triplanar interpolation working set bounded independently of it.
        for start in range(0, len(ids), 131072):
            sl = slice(start, start + 131072)
            tri = mesh.faces[ids[sl]]
            pos = np.einsum("ni,nij->nj", w[sl], mesh.vertices[tri])
            n = unit(np.einsum("ni,nij->nj", w[sl], mesh.vertex_normals[tri]))
            values = sample_triplanar(tile, pos, n, repeat_m)
            values[:, :3] = _srgb_encode(values[:, :3])
            out[y[sl], x[sl]] = np.rint(np.clip(values, 0, 1) * 255).astype(np.uint8)
            cover[y[sl], x[sl]] = True
    if not cover.any():
        raise ValueError("No covered UV texels")
    # Claim the nearest valid samples for texture-filtering padding; no edits to
    # covered charts and no new unwrap, LOD, shape or native normal changes.
    closest = tuple(distance_transform_edt(~cover, return_indices=True, return_distances=False))
    return out[closest], dict(texels=int(cover.sum()),
                              atlas_coverage=float(cover.mean()), repeat_m=repeat_m)


def package(uv, high_path, tile_dir, output, policy, *, size=2048):
    """Complete the same portable GLB/native high-normal pipeline as V3."""
    import numpy as np
    from PIL import Image
    import trimesh
    from bake_static import load_static
    from v3_mesh import mesh_npz
    from v3_material import normal_bake
    from prepare_static import write_native_source
    from v3_common import atomic_json
    from view_pipeline import material_prior

    uv, high_path, tile_dir, output = map(Path, (uv, high_path, tile_dir, output))
    if policy not in ("bare", "dielectric", "mixed", "oxidized"):
        raise ValueError("Invalid material policy")
    mesh = load_static(uv)
    high = mesh_npz(high_path)
    # Keep FLUX's seamless color; only use IID's registered material scalars.
    rgb = np.asarray(Image.open(tile_dir / "T_Surface_BaseColor.png").convert("RGB"))
    with Image.open(tile_dir / "iid/T_Surface_Roughness.png") as im:
        rough = np.asarray(im.convert("L"))
    with Image.open(tile_dir / "iid/T_Surface_Metallic.png") as im:
        metal = np.asarray(im.convert("L"))
    if policy == "bare":
        metal = np.full_like(metal, 255)
    elif policy == "dielectric":
        metal = np.zeros_like(metal)
    else:
        metal = np.uint8(np.clip((metal.astype(float)-105)/90, 0, 1)*255)
    data, stats = project_tile(mesh, rgb, rough, metal, size=size)
    data = material_prior(data, policy)
    packed = np.full(data.shape[:2] + (3,), 255, dtype=np.uint8)
    packed[:, :, 1:] = data[:, :, 3:]
    atlas = Image.fromarray(data[:, :, :3])
    normal, normal_stats = normal_bake(mesh, high, size=size)
    output.parent.mkdir(exist_ok=True, parents=True)
    atlas.save(output.with_name("Atlas_BaseColor.png"))
    normal.save(output.with_name("Atlas_NormalGL.png"))
    Image.fromarray(packed[:, :, 1]).save(output.with_name("Roughness.png"))
    Image.fromarray(packed[:, :, 2]).save(output.with_name("Metallic.png"))
    mesh.visual.material = trimesh.visual.material.PBRMaterial(
        baseColorTexture=atlas, normalTexture=normal,
        metallicFactor=1., roughnessFactor=1., metallicRoughnessTexture=Image.fromarray(packed))
    temp = output.with_name(output.stem + ".tmp.glb")
    mesh.export(temp)
    check = load_static(temp)
    if (check.visual.material.baseColorTexture is None
            or check.visual.material.normalTexture is None
            or check.visual.material.metallicRoughnessTexture is None
            or not np.array_equal(check.vertices, mesh.vertices)
            or not np.array_equal(check.faces, mesh.faces)
            or not np.allclose(check.visual.uv, mesh.visual.uv, atol=1e-6)
            or not np.allclose(check.vertex_normals, mesh.vertex_normals, atol=1e-5)):
        raise ValueError("Triplanar final GLB validation failed")
    temp.replace(output)
    temp_source = output.with_name(output.stem + ".tmp.pxh")
    native = write_native_source(high, temp_source)
    if native:
        temp_source.replace(output.with_suffix(".pxh"))
    atomic_json(output.with_name("pbr.json"), dict(**stats,
        material_policy=policy, material_mode="tile", normal_bake=normal_stats,
        native_source=native, faces=len(check.faces), bytes=output.stat().st_size))


if __name__ == "__main__":
    import argparse
    import sys
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    if len(sys.argv) > 1 and sys.argv[1] == "assess":
        import json
        parser = argparse.ArgumentParser(description="Conservative post-FLUX material assessment")
        parser.add_argument("--prompt", required=True)
        parser.add_argument("--surface", required=True)
        parser.add_argument("--reference", required=True, type=Path)
        parser.add_argument("--photo")
        parser.add_argument("--mode", choices=("tile", "auto", "unique"), default="auto")
        parser.add_argument("--output", type=Path, required=True)
        args = parser.parse_args(sys.argv[2:])
        result = assess_reference(args.prompt, args.surface, args.reference, args.photo, args.mode)
        tmp = args.output.with_name(args.output.name + ".tmp")
        tmp.write_text(json.dumps(result, ensure_ascii=False), encoding="utf-8")
        tmp.replace(args.output)
        sys.exit(0)
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("uv", "high_path", "tile_dir", "output"):
        parser.add_argument(name, type=Path)
    parser.add_argument("policy", choices=("bare", "dielectric", "mixed", "oxidized"))
    parser.add_argument("--size", type=int, default=2048, help="Atlas resolution; normal and color use the same size")
    args = parser.parse_args()
    package(**vars(args))
