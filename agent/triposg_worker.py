import sys,time,os,json
from pathlib import Path
t=time.perf_counter()
eco=os.getenv('PIXIE_WORKER_PROFILE')=='eco'
root=Path(sys.argv[1]).resolve()
sys.path[:0]=[str(root/'deps'),str(root/'TripoSG-a2fce33522cebc080247ad35ab811aeeedc19581')]
os.environ.update(HF_HUB_OFFLINE='1',TRANSFORMERS_OFFLINE='1',HF_HUB_DISABLE_TELEMETRY='1')
from flux_worker import guard_torch,MappedCheckpoint
guard_torch(Path.cwd(),"triposg")
import torch,numpy as np,trimesh
from PIL import Image
from triposg.pipelines.pipeline_triposg import TripoSGPipeline,TripoSGVAEModel,TripoSGDiTModel,FlowMatchEulerDiscreteScheduler,BitImageProcessor,Dinov2Model
from accelerate import init_empty_weights
from safetensors import safe_open
print('imports',time.perf_counter()-t)
from triposg.schedulers.scheduling_rectified_flow import RectifiedFlowScheduler
from transformers import Dinov2Config
import struct,gc
def mark(stage):
 torch.cuda.synchronize()
 print(stage,round(time.perf_counter()-t,3),int(torch.cuda.max_memory_allocated()/1048576))
def load(name,cls):
 path=(root/'weights')/name
 with init_empty_weights():
  if cls==Dinov2Model:model=cls(Dinov2Config.from_pretrained(path,local_files_only=True))
  else:model=cls.from_config(cls.load_config(path,local_files_only=True))
 file=next(path.glob('*.safetensors'))
 if eco:
  from accelerate import cpu_offload
  weights=MappedCheckpoint(file,model)
  model.half().eval()
  cpu_offload(model,execution_device=torch.device('cuda:0'),offload_buffers=True,state_dict=weights)
  mark(name);return model
 state={}
 with safe_open(file,framework='pt',device='cpu') as sf:keys=set(sf.keys())
 with file.open('rb') as f:
  length=struct.unpack('<Q',f.read(8))[0];data=json.loads(f.read(length));start=f.tell()
  for k in sorted(keys,key=lambda k:data[k]['data_offsets'][0]):
   info=data[k];begin,end=info['data_offsets'];f.seek(start+begin)
   dt={'F16':torch.float16,'F32':torch.float32,'BF16':torch.bfloat16,'I64':torch.int64}[info['dtype']]
   buf=bytearray(end-begin)
   if f.readinto(buf)!=len(buf):raise EOFError(k)
   tensor=torch.frombuffer(buf,dtype=dt).reshape(info['shape'])
   state[k]=tensor.to('cuda',dtype=torch.float16 if tensor.is_floating_point() else dt)
   del tensor,buf
 model.load_state_dict(state,strict=True,assign=True)
 model.eval()
 model.to('cuda',dtype=torch.float16)
 mark(name);return model
encoder=load('image_encoder_dinov2',Dinov2Model)

pipe=TripoSGPipeline(vae=load('vae',TripoSGVAEModel),transformer=load('transformer',TripoSGDiTModel),scheduler=RectifiedFlowScheduler.from_pretrained(str(root/'weights/scheduler'),local_files_only=True),image_encoder_dinov2=encoder,feature_extractor_dinov2=BitImageProcessor.from_pretrained(str(root/'weights/feature_extractor_dinov2'),local_files_only=True))
mark('loaded')
import triposg.pipelines.pipeline_triposg as pp
orig=pp.hierarchical_extract_geometry
def trace(*a,**kw):
 mark('diffusion_done')
 v=orig(*a,**kw);mark('decode_done');return v
pp.hierarchical_extract_geometry=trace
with torch.inference_mode():
 v,f=pipe(image=Image.open('input.png').convert('RGB'),generator=torch.Generator(device='cuda').manual_seed(61),num_inference_steps=50,guidance_scale=7.0,use_flash_decoder=False,dense_octree_depth=7,hierarchical_octree_depth=8).samples[0]
np.savez('raw.npz',vertices=v,faces=f)
mesh=trimesh.Trimesh(v,f,process=False)
mesh.export('raw.glb')

mark('exported')
print(len(v),len(f),mesh.bounds,mesh.is_watertight,mesh.is_winding_consistent,mesh.volume)
