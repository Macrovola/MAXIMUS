import urllib.request, socket, time, json
UA={"User-Agent":"MAXIMUS-GEOINT-Tracker/1.0 (github.com/Macrovola/MAXIMUS)","Accept":"application/json"}
urls=[
"https://opensky-network.org/api/states/all",
"https://api.adsb.lol/v2/mil",
"https://api.adsb.lol/v2/ladd",
"https://api.airplanes.live/v2/mil",
"https://opendata.adsb.fi/api/v2/mil",
"https://meri.digitraffic.fi/api/ais/v1/locations",
"https://meri.digitraffic.fi/api/ais/v1/vessels",
"https://tfr.faa.gov/tfr2/list.jsp",
"https://tfr.faa.gov/tfrapi/exportTfrList",
"https://api.vesselfinder.com/",
"https://www.gdacs.org/gdacsapi/api/events/geteventlist/EVENTS4APP",
]
for u in urls:
    t=time.time()
    try:
        r=urllib.request.urlopen(urllib.request.Request(u,headers=UA),timeout=60); b=r.read(30_000_000)
        print(f"{r.status} {len(b):>9} {time.time()-t:5.1f}s {u} | {b[:220].decode('utf-8','replace')!r}")
        if "states/all" in u:
            j=json.loads(b);print("  opensky states:",len(j.get("states") or []))
        if u.endswith("/mil") or u.endswith("/ladd"):
            j=json.loads(b);ac=j.get("ac") or j.get("aircraft") or [];print("  aircraft:",len(ac), ac[0] if ac else None)
        if "locations" in u:
            j=json.loads(b);f=j.get("features",[]);print("  vessels:",len(f), f[0] if f else None)
        if "vessels" in u and "digitraffic" in u:
            j=json.loads(b);print("  vessel meta:",len(j), j[0] if j else None)
    except Exception as e:
        print(f"ERR {type(e).__name__}: {str(e)[:100]} {u}")
# Kystverket open AIS TCP stream
try:
    s=socket.create_connection(("153.44.253.27",5631),timeout=20); s.settimeout(5)
    buf=b"";t=time.time()
    while time.time()-t<15:
        try:
            d=s.recv(65536)
            if not d: break
            buf+=d
        except socket.timeout: break
    lines=buf.decode("ascii","replace").splitlines()
    print("kystverket bytes",len(buf),"lines",len(lines),lines[:3])
except Exception as e: print("kystverket ERR",e)
