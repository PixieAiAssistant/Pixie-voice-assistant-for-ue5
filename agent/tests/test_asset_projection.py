"""Run under the installed model runtime for tests requiring geometry libraries."""
import sys
import unittest
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))

try:
    import numpy as np
    import trimesh
    from multiview import cameras, reconcile
except ImportError:
    np = None


@unittest.skipIf(np is None, "geometry runtime unavailable")
class ProjectionTests(unittest.TestCase):
    def test_bake_tangent_continuity_and_glb_handedness(self):
        from bake_static import corner_tangents, tangent_frame
        mesh = trimesh.Trimesh([[0,0,0],[1,0,0],[0,1,0],[1,1,0]],
                               [[0,1,2],[2,1,3]],process=False)
        for sign in (-1,1):
            mesh.visual = trimesh.visual.TextureVisuals(
                uv=np.array([[0,0],[1,0],[0,-sign],[1,-.6*sign]],float))
            t = corner_tangents(mesh)
            np.testing.assert_allclose(t[0,1], t[1,1], atol=1e-6)
            np.testing.assert_allclose(t[0,2], t[1,0], atol=1e-6)
            np.testing.assert_allclose(t[...,3],sign)
            frames = tangent_frame(t,[0,1],np.full((2,3),1/3),np.array([[0.,0.,1.]]*2))
            np.testing.assert_allclose(np.linalg.det(frames),-sign,atol=1e-6)
            np.testing.assert_allclose(frames@frames.transpose(0,2,1),np.stack([np.eye(3)]*2),atol=1e-6)

    def test_static_roundtrip_preserves_custom_normals(self):
        import tempfile
        from bake_static import load_static
        mesh = trimesh.creation.box()
        normals = np.tile([0., .6, .8], (len(mesh.vertices), 1))
        mesh.vertex_normals = normals
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp)/"test.glb"
            mesh.export(path)
            np.testing.assert_allclose(load_static(path).vertex_normals, normals, atol=1e-6)

    def test_material_spikes_are_confined_to_one_chart(self):
        from multiview import stabilize_material
        data=np.full((9,9,5),145,np.uint8)
        data[4,4]=[145,145,145,8,12]
        chart=np.zeros((9,9),int)
        chart[:,5:]=1
        stabilize_material(data,chart)
        self.assertEqual(data[4,4,4],12)
        chart[:]=0
        data[4,4,0]=10
        stabilize_material(data,chart)
        self.assertEqual(data[4,4,4],12)
        data[4,4,0]=145
        stabilize_material(data,chart)
        np.testing.assert_array_equal(data[4,4],[145]*5)

    def test_dynamic_mesh_nonmanifold_bake(self):
        from prepare_static import native_buffers
        high=trimesh.Trimesh([[0,0,0],[1,0,0],[0,1,0],[0,-1,0],[0,0,1]],
            [[0,1,2],[0,1,2],[1,0,3],[0,1,4],[0,1,1]],process=False)
        v,n,f=native_buffers(high)
        self.assertEqual(len(f),3)
        self.assertEqual(len(np.unique(f)),9)
        np.testing.assert_array_equal(v[f],high.vertices[high.faces[[0,2,3]]])
        np.testing.assert_allclose(n[f],high.vertex_normals[high.faces[[0,2,3]]])

    def test_view_detail(self):
        from view_pipeline import clean_view
        rgb=np.full((17,17,3),170,np.uint8)
        rgb[:,4]=25
        rgb[6,10]=0
        out=clean_view(rgb)
        self.assertTrue((out[:,4]==25).all())
        self.assertTrue((out[6,10]==170).all())

    def test_worker_memory_guard_is_in_mib(self):
        from unittest.mock import Mock, patch
        from flux_worker import Budget
        budget = Budget.__new__(Budget)
        budget.peak = budget.base = budget.rss = 0
        budget.limit = 8000
        budget.min_ram=1300
        budget.min_commit=4096
        budget.reason=budget.pressure_since=None
        budget.read = lambda: (16384, 15000, 1384)
        proc = Mock()
        proc.memory_info.return_value.rss = 100*1048576
        with patch("flux_worker.commit_free",return_value=4096),patch("psutil.virtual_memory") as vm:
            vm.return_value.available = 1300*1048576
            budget.sample(proc)
            vm.return_value.available -= 1
            budget.sample(proc)
            budget.pressure_since-=2
            with self.assertRaises(SystemExit) as exc:
                budget.sample(proc)
            self.assertEqual(exc.exception.code, 74)

    def test_surface_error_detects_displaced_plane(self):
        from prepare_static import surface_error
        mesh = trimesh.creation.box()
        self.assertAlmostEqual(surface_error(mesh,mesh.vertices,mesh.faces),0.,places=6)
        self.assertGreater(surface_error(mesh,mesh.vertices*.98,mesh.faces),.009)

    def test_zero_area_uv_has_finite_fallback(self):
        from bake_static import corner_tangents
        mesh=trimesh.creation.box()
        mesh.visual=trimesh.visual.TextureVisuals(uv=np.zeros((8,2)))
        t=corner_tangents(mesh)
        self.assertTrue(np.isfinite(t).all())
        np.testing.assert_allclose(t[...,3],-1)

    def test_material_prior_requires_explicit_oxidized_policy(self):
        from view_pipeline import material_prior
        samples = np.array([[[30,140,130,100,160],[175,65,21,130,235],
                             [130,130,130,105,125],[5,5,5,120,0]]],dtype=np.uint8)
        np.testing.assert_array_equal(material_prior(samples.copy(),"mixed"),samples)
        out = material_prior(samples.copy(),"oxidized")
        np.testing.assert_array_equal(out[0,:,4],[0,0,230,0])
        self.assertGreaterEqual(out[0,1,3],190)
        np.testing.assert_array_equal(samples[:,:,:3],out[:,:,:3])

    def test_orthographic_margin_and_round_trip(self):
        from multiview import camera_widths
        mesh = trimesh.creation.box(extents=[1, 1, .95])
        mesh.apply_translation([9,-2,3])
        delta = mesh.vertices - mesh.bounds.mean(0)
        widths = camera_widths(mesh, 10)
        np.testing.assert_allclose(widths[:6],1.14)
        self.assertTrue(np.all(widths[6:] > widths[0]))
        for width,cam in zip(widths,cameras(10)):
            projected = delta @ cam.T / width
            self.assertLessEqual(np.abs(projected[:,:2]).max(),.450001)
            np.testing.assert_allclose(projected @ cam * width,delta,atol=1e-6)

    def test_depth_and_project_share_per_view_widths(self):
        from multiview import render, project
        from PIL import Image
        from tempfile import TemporaryDirectory
        mesh = trimesh.creation.box(extents=[1, .95, .9])
        mesh.visual = trimesh.visual.TextureVisuals(uv=np.array(
            [[.05,.05],[.05,.25],[.25,.05],[.25,.25],
             [.55,.55],[.55,.95],[.95,.55],[.95,.95]]))
        with TemporaryDirectory() as tmp:
            d = Path(tmp)
            render(mesh, d, 768)
            widths = np.load(d / "widths.npy")
            self.assertIn(len(widths), (6,10))
            for i in range(len(widths)):
                with Image.open(d / f"normal_{i}.png") as image:
                    left, top, right, bottom = image.getbbox()
                self.assertGreaterEqual(min(left, top, 768-right, 768-bottom),38)
            colors = np.full((len(widths),768,768,3),123,np.uint8)
            data,fraction = project(mesh,d,colors,size=128)
            self.assertGreater(fraction,.95)
            self.assertLessEqual(np.abs(data.astype(float)-123).max(),1)

    def test_real_camera_frames(self):
        for count in (6,10):
            frames=list(cameras(count))
            self.assertEqual(len(frames),count)
            for cam in frames:
                np.testing.assert_allclose(cam@cam.T,np.eye(3),atol=1e-6)
                self.assertAlmostEqual(np.linalg.det(cam),1,places=5)
            self.assertEqual(len(set(tuple(x[2]) for x in frames)),count)

    def test_paired_seam_is_local(self):
        # The shared edge has reversed vertex order in the other triangle.
        uv=np.array([[.25,.25],[.25,.75],[.05,.5],[.75,.75],[.75,.25],[.95,.5]])
        mesh=trimesh.Trimesh([[0,0,0],[1,0,0],[0,1,0],[1,0,0],[0,0,0],[0,-1,0]],
            [[0,1,2],[3,4,5]],visual=trimesh.visual.TextureVisuals(uv=uv),process=False)
        data=np.zeros((32,32,5),dtype=np.uint8)
        data[:,16:]=200
        # Separate material regions must remain distinct in guarded mode.
        from multiview import correct_color_seams
        guarded=correct_color_seams(mesh,data.copy())
        np.testing.assert_array_equal(guarded,data)
        near=data.copy()
        near[:,16:,:3]=20
        corrected=correct_color_seams(mesh,near.copy())
        np.testing.assert_array_equal(corrected[:,:,3:],near[:,:,3:])
        self.assertLess(abs(float(corrected[16,7,0])-float(corrected[16,23,0])),5)
        out=reconcile(mesh,data.copy())
        np.testing.assert_array_equal(out[:,10:22],data[:,10:22])
        self.assertLess(abs(float(out[16,7,0])-float(out[16,23,0])),5)
        np.testing.assert_array_equal(out[:,:,0],out[:,:,4])

    def test_unsplit_mesh_no_change(self):
        mesh=trimesh.creation.box()
        mesh.visual=trimesh.visual.TextureVisuals(uv=np.zeros((8,2)))
        data=np.arange(1280,dtype=np.uint8).reshape(16,16,5)
        np.testing.assert_array_equal(reconcile(mesh,data.copy()),data)


if __name__=="__main__":
    unittest.main()
