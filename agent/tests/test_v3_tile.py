"""CPU-only regression tests for conservative V3 homogeneous material mode."""
from pathlib import Path
import json
import subprocess
import sys
import tempfile
import unittest

import v3_tile


class TileRouterTests(unittest.TestCase):
    def test_confident_single_material(self):
        cases = (
            ("concrete statue", "uniform rough gray concrete"),
            ("weathered metal pipe", "rusty steel"),
            ("wooden table", "one uniform oak wood finish throughout"),
            ("цельнодеревянный стол из дуба без декора", "дубовая древесина"),
            ("table", "homogeneous oak wood throughout"),
            ("concrete slab", "uniform concrete base color"),
            ("Каменная статуя", "однородная каменная текстура"),
            ("Столб из бетона", "однородный бетон"),
            ("make a stone gargoyle statue", "weathered gray stone"),
            ("сделай мне статую с горгульей", "однородный камень"),
            ("сделай мне каменную статую с горгульей", "серый камень"),
        )
        for p, s in cases:
            with self.subTest(p=p, s=s):
                self.assertTrue(v3_tile.use_fast_path(p, s))

    def test_ambiguous_routes_are_unique_even_with_tile_hint(self):
        cases = (
            ("object", "plain smooth finish"),
            ("table", "wood"),
            ("сделай стол", "дерево"),
            ("wood tabletop with metal legs", "uniform oak wood"),
            ("деревянная столешница с металлическими ножками", "дубовая древесина"),
            ("concrete statue with an inscription", "single rough concrete finish"),
            ("statue with metal plaque", "uniform gray stone"),
            ("wooden chair", "oak wood and blue paint on seat"),
            ("solid stone block", "stone, red on top"),
            ("block", "stone and wood"),
            ("metal plate", "steel with copper"),
            ("statue", "white and red stone"),
            ("car", "single uniform metallic finish"),
            ("backpack", "uniform black plastic"),
            ("glass sculpture", "one smooth material"),
            ("бетонная статуя с надписью", "однородный бетон"),
            ("make a stone gargoyle statue holding a golden sword", "weathered stone"),
            ("сделай статую с горгульей, чтобы у неё был золотой меч в руках", "однородный камень"),
            ("сделай мне статую с горгульей", "матовый однородный материал"),
        )
        for p, s in cases:
            with self.subTest(p=p, s=s):
                self.assertFalse(v3_tile.use_fast_path(p, s))
                self.assertFalse(v3_tile.use_fast_path(p, s, mode="tile"))
        self.assertFalse(v3_tile.use_fast_path("statue", "uniform gray stone", photo=Path("photo.png")))
        self.assertFalse(v3_tile.use_fast_path("statue", "uniform gray stone", mode="unique"))
        self.assertFalse(v3_tile.use_fast_path("statue", "uniform gray stone", mode="invalid"))


    def test_explicit_negation_does_not_veto_real_positive_features(self):
        p = "A single carved stone gargoyle statue with folded wings, no text, no paint or decoration"
        s = "Entire object consists of one uniform weathered grey limestone stone material with natural fine stone grain, no other materials, matte"
        self.assertTrue(v3_tile.use_fast_path(p,s))
        self.assertTrue(v3_tile.use_fast_path("stone statue without lettering or logos",s))
        self.assertTrue(v3_tile.use_fast_path("stone statue without a pedestal",s))
        self.assertFalse(v3_tile.use_fast_path("stone statue without text but with a logo",s))
        self.assertFalse(v3_tile.use_fast_path("stone statue, no logos, with gold sword",s))
        self.assertFalse(v3_tile.use_fast_path("stone statue with text, no paint",s))
        self.assertFalse(v3_tile.use_fast_path("stone statue without lettering, with a plaque",s))

    def test_material_policy(self):
        self.assertEqual(v3_tile.resolve_tile_policy("statue", "concrete", "mixed"), "dielectric")
        self.assertEqual(v3_tile.resolve_tile_policy("pipe", "rusty steel", "mixed"), "mixed")
        self.assertEqual(v3_tile.resolve_tile_policy("pipe", "rusty steel", "oxidized"), "oxidized")
        self.assertEqual(v3_tile.resolve_tile_policy("fixture", "steel", "bare"), "bare")


class TileWorkerTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        try:
            import numpy as np
            import trimesh
            from PIL import Image
            import scipy
            import xatlas
            import embreex
            import fast_simplification
            from v3_material import normal_bake
        except ImportError as exc:
            raise unittest.SkipTest(f"Optional ML runtime not installed: {exc}")
        cls.np, cls.trimesh, cls.Image = np, trimesh, Image


    def test_post_reference_route_uses_visual_evidence(self):
        np, Image = self.np, self.Image
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp)
            y,x = np.mgrid[-1:1:256j,-1:1:256j]
            mask = (x*x+y*y) < .68
            shade = np.clip(.64 + .24*x - .14*y, .30, .95)
            base = np.array([185.,145.,104.])
            shade_rgb = np.broadcast_to(255., (256,256,3)).copy()
            shade_rgb[mask] = shade[mask,None] * base
            uniform = p / "uniform.png"
            Image.fromarray(shade_rgb.astype(np.uint8)).save(uniform)
            result = v3_tile.assess_reference("table", "oak wood", uniform)
            self.assertEqual(result["route"], "tile", result)
            self.assertEqual(result["material_brief"], "oak wood")
            self.assertGreater(result["confidence"], .8)
            self.assertEqual(v3_tile.assess_reference("table", "", uniform)["route"], "unique")
            rgb = shade_rgb.copy()
            part = mask & (x > .30)
            rgb[part] = shade[part,None] * np.array([85.,135.,215.])
            mixed = p / "mixed.png"
            Image.fromarray(rgb.astype(np.uint8)).save(mixed)
            self.assertEqual(v3_tile.assess_reference("table", "oak wood", mixed)["route"], "unique")
            self.assertEqual(v3_tile.assess_reference("table", "oak wood", mixed, mode="tile")["route"], "unique")
            # Equal chromaticity, strong discontinuity: distinct gray material
            # region or hard shadow; no robust distinction, so abstain.
            rgb = np.broadcast_to(255., (256,256,3)).copy()
            rgb[mask] = shade[mask,None]*190
            rgb[part] *= .32
            value_mixed = p / "value.png"
            Image.fromarray(rgb.astype(np.uint8)).save(value_mixed)
            self.assertEqual(v3_tile.assess_reference("statue", "stone", value_mixed)["route"], "unique")
            self.assertEqual(v3_tile.assess_reference("statue, no text", "uniform limestone", value_mixed)["route"], "unique")
            # Hard shading may be acceptable on rough mineral, when both
            # regions exhibit common fine grain. Unlike the smooth split
            # above, this physical texture survives the illumination step.
            noise = np.random.default_rng(42).normal(1,.13,(256,256))
            rough_rgb = np.broadcast_to(255., (256,256,3)).copy()
            value = shade * 180 * noise
            value[part] *= .50
            rough_rgb[mask] = np.clip(value[mask,None],0,255)
            rough_file = p / "rough_shade.png"
            Image.fromarray(rough_rgb.astype(np.uint8)).save(rough_file)
            rough_result = v3_tile.assess_reference("stone statue no text", "uniform rough limestone grain", rough_file)
            self.assertEqual(rough_result["route"], "tile",rough_result)
            rgb = np.broadcast_to(255., (256,256,3)).copy()
            rgb[mask] = shade[mask,None]*190
            gray_shaded = p / "gray.png"
            Image.fromarray(rgb.astype(np.uint8)).save(gray_shaded)
            self.assertEqual(v3_tile.assess_reference("statue", "stone", gray_shaded)["route"], "tile")
            self.assertEqual(v3_tile.assess_reference("statue", "stone", gray_shaded,photo=uniform)["route"], "unique")
            self.assertEqual(v3_tile.assess_reference("statue", "stone", gray_shaded,mode="unique")["route"], "unique")
            self.assertEqual(v3_tile.assess_reference("statue", "stone", "missing.png")["route"], "unique")
            self.assertEqual(v3_tile.assess_reference("statue with golden sword", "stone", gray_shaded)["route"], "unique")
            self.assertEqual(v3_tile.assess_reference("wood tabletop with metal legs", "wood", uniform)["route"], "unique")
            # A bright polished stone sculpture can have dark recesses in its
            # carving without containing a second material. A broad gray patch
            # still cannot be explained by that localized shadow evidence.
            light = np.broadcast_to(255., (256,256,3)).copy()
            smooth = .84 + .06*x - .025*y
            for center in (-.31, .12, .48):
                smooth -= .43*np.exp(-((x-center-.06*np.sin(8*y))/.028)**2)
            light[mask] = 255*smooth[mask,None]
            marble = p / "marble.png"
            Image.fromarray(light.astype(np.uint8)).save(marble)
            result = v3_tile.assess_reference("classical marble sculpture", "white polished marble", marble)
            self.assertEqual(result["route"], "tile", result)
            self.assertEqual(result["reason"], "localized_shadows_on_light_mineral", result)
            light[part] *= .65
            split = p / "marble_split.png"
            Image.fromarray(light.astype(np.uint8)).save(split)
            self.assertEqual(v3_tile.assess_reference("classical marble sculpture", "white polished marble", split)["route"], "unique")
            self.assertEqual(v3_tile.assess_reference("marble statue with gold sword", "white polished marble", marble)["route"], "unique")
            # Complex photo backgrounds, conflicting shape pieces and small
            # reference images never supply affirmative material evidence.
            rgb[:30,:] = [70,90,160]
            background = p / "background.png"
            Image.fromarray(rgb.astype(np.uint8)).save(background)
            self.assertEqual(v3_tile.assess_reference("statue", "stone", background)["route"], "unique")
            out = p / "route.json"
            command = [sys.executable, str(Path(v3_tile.__file__).resolve()), "assess", "--prompt", "table",
                       "--surface", "oak wood", "--reference", str(uniform), "--output", str(out), "--mode", "auto"]
            run = subprocess.run(command, capture_output=True, text=True, timeout=30)
            self.assertEqual(run.returncode,0,run.stdout+run.stderr)
            self.assertEqual(json.loads(out.read_text())["route"], "tile")

    def test_periodic_local_projection_and_shared_channels(self):
        np = self.np
        # All scalar values equal the linear RGB channel, so this also proves
        # the same projection, blend and wrap are used for each PBR property.
        values = np.arange(16, dtype=float).reshape(4,4) / 15
        tile = np.repeat(values[:, :, None], 5, axis=2)
        pos = np.array([[.23,.37,.61], [.23,1.37,.61], [1.23,.37,.61]])
        n = np.tile([0.,0.,1.], (3,1))
        sampled = v3_tile.sample_triplanar(tile, pos, n, 1.0)
        np.testing.assert_allclose(sampled[0], sampled[1])
        np.testing.assert_allclose(sampled[0], sampled[2])
        np.testing.assert_allclose(sampled[:,0], sampled[:,4])
        a = v3_tile.sample_triplanar(tile, pos[:1], np.array([[1.,0.,0.]]), 1.)
        b = v3_tile.sample_triplanar(tile, pos[:1], np.array([[0.,1.,0.]]), 1.)
        mixed = v3_tile.sample_triplanar(tile, pos[:1], np.array([[2**-.5,2**-.5,0.]]), 1.)
        np.testing.assert_allclose(mixed, (a+b)/2)

    def test_worker_cli_preserves_geometry_and_native_normals(self):
        np, tm, Image = self.np, self.trimesh, self.Image
        from bake_static import load_static
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp); tile = p / "surface"; (tile / "iid").mkdir(parents=True)
            v = np.array([[0.,0.,0.], [0.,0.,1.], [1.,0.,1.], [1.,0.,0.]], dtype=float)
            f = np.array([[0,1,2], [0,2,3]], dtype=int)
            mesh = tm.Trimesh(v, f, process=False,
                visual=tm.visual.TextureVisuals(uv=np.array([[.15,.15], [.15,.85], [.85,.85], [.85,.15]]),
                    material=tm.visual.material.PBRMaterial(baseColorTexture=Image.new("RGB", (4,4), "gray"))))
            mesh.export(p / "UV.glb")
            np.savez(p / "high.npz", vertices=v + [0.,.001,0.], faces=f)
            x, y = np.meshgrid(np.arange(16), np.arange(16))
            rgb = np.uint8(np.dstack((60 + x * 4, 90 + y * 5, 120 + x * 3)))
            rough = np.uint8(50+x*10); metallic = np.uint8(y*16)
            Image.fromarray(rgb).save(tile / "T_Surface_BaseColor.png")
            Image.fromarray(rough).save(tile / "iid/T_Surface_Roughness.png")
            Image.fromarray(metallic).save(tile / "iid/T_Surface_Metallic.png")
            command = [sys.executable, str(Path(v3_tile.__file__).resolve()), str(p / "UV.glb"),
                str(p / "high.npz"), str(tile), str(p / "Static.glb"), "dielectric", "--size", "64"]
            result = subprocess.run(command, capture_output=True, text=True, timeout=60)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            initial, final = load_static(p / "UV.glb"), load_static(p / "Static.glb")
            np.testing.assert_array_equal(initial.vertices, final.vertices)
            np.testing.assert_array_equal(initial.faces, final.faces)
            np.testing.assert_allclose(initial.vertex_normals, final.vertex_normals, atol=1e-5)
            np.testing.assert_allclose(initial.visual.uv, final.visual.uv, atol=1e-6)
            final_mat = final.visual.material
            self.assertEqual(final_mat.normalTexture.size, (64,64))
            self.assertEqual(final_mat.baseColorTexture.size, (64,64))
            mr = np.asarray(final_mat.metallicRoughnessTexture)
            self.assertTrue((mr[:,:,2] == 0).all())
            self.assertGreater(np.ptp(mr[:,:,1]), 20)
            self.assertGreater(np.ptp(np.asarray(final_mat.baseColorTexture)[:,:,0]), 20)
            self.assertTrue((p / "Static.pxh").read_bytes().startswith(b"PXH1"))
            stats = json.loads((p / "pbr.json").read_text())
            self.assertEqual(stats["material_mode"], "tile")
            self.assertEqual(stats["normal_bake"]["misses"], 0)
            self.assertGreater(stats["atlas_coverage"], .3)


if __name__ == "__main__":
    unittest.main()
