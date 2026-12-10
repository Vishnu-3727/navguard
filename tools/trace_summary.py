"""Summarise one thread's scheduling from a traceprinter text dump of a QNX kernel trace.

Usage: python tools/trace_summary.py <traceprinter.txt> <pid> <tid>
Make the text with: traceprinter -f <file.kev> > <file.txt>
Times use TRACE_CYCLES_PER_SEC from the trace header (54 MHz on the Pi 5).
"""
import re,sys
HZ=54_000_000  # Pi 5 ClockCycles rate (TRACE_CYCLES_PER_SEC)
path,pid,tid=sys.argv[1],sys.argv[2],sys.argv[3]
ev=[];names={}
pat=re.compile(r't:0x([0-9a-f]+) CPU:(\d+) \S+\s+:(\w+)\s+pid:(\d+) tid:(\d+)')
running_other={}
for line in open(path,encoding='utf-8',errors='replace'):
    m=pat.match(line)
    if not m: continue
    t,c,k,p,th=int(m.group(1),16),int(m.group(2)),m.group(3),m.group(4),m.group(5)
    if p==pid and th==tid: ev.append((t,c,k))
    if k=='THRUNNING': running_other[p]=running_other.get(p,0)+1
out=[];off=0;prev=None
for t,c,k in ev:
    if prev is not None and t<prev-(1<<31): off+=1<<32
    prev=t; out.append(((t+off)/HZ*1e6,c,k))
ready=[t for t,c,k in out if k=='THREADY']; run=[(t,c) for t,c,k in out if k=='THRUNNING']; sl=[t for t,c,k in out if k=='THNANOSLEEP']
per=[b[0]-a[0] for a,b in zip(run,run[1:])]
lat=[];j=0
for r in ready:
    while j<len(run) and run[j][0]<r: j+=1
    if j<len(run): lat.append(run[j][0]-r)
exe=[];k=0
for t,c in run:
    while k<len(sl) and sl[k]<t: k+=1
    if k<len(sl): exe.append(sl[k]-t)
def s(x): x=sorted(x); return f"min {x[0]:.1f}  p50 {x[len(x)//2]:.1f}  p99 {x[max(0,int(len(x)*.99)-1)]:.1f}  max {x[-1]:.1f} us (n={len(x)})"
print("activation period:", s(per))
print("ready-to-running (scheduling latency):", s(lat))
print("running-to-sleep (loop body incl. kernel calls):", s(exe))
top=sorted(running_other.items(),key=lambda x:-x[1])[:5]
print("busiest pids by THRUNNING events:", top)
