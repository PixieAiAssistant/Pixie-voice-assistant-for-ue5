"""Small torch SDPA-compatible adapter for the pinned V3 attention interface.

Does not import or distribute FlashAttention. The isolated V3 environment has
torch's CUDA efficient attention implementation. All entry points preserve
the same packing convention as the tested local prototype.
"""
import torch
from torch.nn.functional import scaled_dot_product_attention as sdpa


def flash_attn_qkvpacked_func(x):
    return sdpa(*(v.transpose(1,2) for v in x.unbind(2))).transpose(1,2)


def flash_attn_varlen_kvpacked_func(q,kv,cq,ck,mq,mk):
    k,v=kv.unbind(1)
    return torch.ops.aten._efficient_attention_forward(
        q[None].contiguous(),k[None].contiguous(),v[None].contiguous(),
        None,cq,ck,int(mq),int(mk),0.,0)[0][0]


def flash_attn_varlen_qkvpacked_func(x,c,m):
    return flash_attn_varlen_kvpacked_func(x[:,0],x[:,1:],c,c,m,m)
