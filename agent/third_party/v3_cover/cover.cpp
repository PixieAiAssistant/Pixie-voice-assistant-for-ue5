#include <algorithm>
#include <cmath>
#include <cstdint>
using namespace std;
// 1536^3 requires 32 cell bits. Reserve the remaining 31 non-sign bits for the face.
constexpr int kTriangleBits = 31;

// Clip a projected triangle to each grid square, then emit its actual depth span.
// One lane per square. Vertices, edges and triangles wholly inside a voxel are covered.
struct P { double x, y, z; };

int clip(const P* src, int count, P* dst, int axis, double bound, bool lower) {
    int n = 0;
    for (int i=0; i<count; ++i) {
        P a=src[(i+count-1)%count], b=src[i];
        double da=(axis==0?a.x:a.y)-bound, db=(axis==0?b.x:b.y)-bound;
        bool ai=lower?da>=0:da<=0, bi=lower?db>=0:db<=0;
        if (ai!=bi) {
            double t=da/(da-db);
            dst[n++]={a.x+t*(b.x-a.x),a.y+t*(b.y-a.y),a.z+t*(b.z-a.z)};
        }
        if (bi) dst[n++]=b;
    }
    return n;
}

int cell(double v, int r) { return max(0,min(r-1,int(floor(v)))); }

template<bool Emit> void raster(int tid_input,const float* triangles, int r, int64_t* counts,
                                           const int64_t* offsets, int64_t* out) {
    int tid=tid_input;
    const float* v=triangles+int64_t(tid)*9;
    double n[3];
    for(int d=0;d<3;d++) {
        int i=(d+1)%3,j=(d+2)%3;
        n[d]=double(v[3+i]-v[i])*(v[6+j]-v[j])-double(v[3+j]-v[j])*(v[6+i]-v[i]);
    }
    int z=0;
    for(int d=1;d<3;d++) if(fabs(n[d])>fabs(n[z])) z=d;
    if(n[z]==0) { if(!Emit && 0==0) counts[tid]=0; return; }
    int x=(z+1)%3,y=(z+2)%3;
    P tri[3];
    for(int i=0;i<3;i++) tri[i]={double(v[3*i+x])*r,double(v[3*i+y])*r,double(v[3*i+z])*r};
    int x0=cell(fmin(tri[0].x,fmin(tri[1].x,tri[2].x)),r);
    int x1=cell(fmax(tri[0].x,fmax(tri[1].x,tri[2].x)),r);
    int y0=cell(fmin(tri[0].y,fmin(tri[1].y,tri[2].y)),r);
    int y1=cell(fmax(tri[0].y,fmax(tri[1].y,tri[2].y)),r), w=x1-x0+1;
    int used;
    if(0==0) used=0;

    for(int k=0;k<w*(y1-y0+1);k+=1) {
        int ix=x0+k%w,iy=y0+k/w;
        P a[12],b[12];
        int m=clip(tri,3,a,0,ix,true);
        m=clip(a,m,b,0,ix+1,false);
        m=clip(b,m,a,1,iy,true);
        m=clip(a,m,b,1,iy+1,false);
        if(!m) continue;
        double low=b[0].z,high=low;
        for(int j=1;j<m;j++) {low=fmin(low,b[j].z); high=fmax(high,b[j].z);}
        int start=cell(low,r),end=cell(high,r);
        int slot=used;used+=end-start+1;
        if(Emit) for(int iz=start;iz<=end;iz++) {
            int p[3]; p[x]=ix;p[y]=iy;p[z]=iz;
            const int64_t key=(int64_t(p[0])*r+p[1])*r+p[2];
            out[offsets[tid]+slot+iz-start]=(key<<kTriangleBits)|tid;
        }
    }

    if(!Emit && 0==0) counts[tid]=used;
}

extern "C" __declspec(dllexport) void cpu_pairs(int n,const float* tri,int r,int64_t* counts,int64_t* offsets,int64_t* out){
 for(int i=0;i<n;++i){
  if(out)raster<true>(i,tri,r,counts,offsets,out);
  else raster<false>(i,tri,r,counts,offsets,out);
 }
}
