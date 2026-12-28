import urllib.request, json, re, urllib.parse
UA={"User-Agent":"MAXIMUS-GEOINT-Tracker/1.0 (github.com/Macrovola/MAXIMUS)"}
def get(u):
    return urllib.request.urlopen(urllib.request.Request(u,headers=UA),timeout=60).read()
w=json.loads(get("https://en.wikipedia.org/w/api.php?action=parse&page=List_of_news_television_channels&prop=wikitext|sections&format=json&formatversion=2"))
wt=w["parse"]["wikitext"]; print("wikitext chars",len(wt))
print("sections:",[s["line"] for s in w["parse"]["sections"]][:80])
i=wt.find("{|"); print(wt[:1200]); print("-----"); print(wt[i:i+2500]); print("-----"); j=wt.find("{|",len(wt)//2); print(wt[j:j+1500])
links=re.findall(r"\[\[([^\]|#]+)",wt); print("links",len(links), links[:60])
t=urllib.parse.quote("Al Jazeera English|BBC News (TV channel)|NHK World-Japan|France 24")
d=json.loads(get(f"https://www.wikidata.org/w/api.php?action=wbgetentities&sites=enwiki&titles={t}&props=claims|sitelinks&format=json"))
for k,v in d["entities"].items():
    c=v.get("claims",{}); g=lambda p:[x["mainsnak"].get("datavalue",{}).get("value") for x in c.get(p,[])]
    print(k, "yt",g("P2397"),"web",g("P856")[:1],"country",g("P17")[:1],"p31",[x.get("id") for x in g("P31") if isinstance(x,dict)][:4],"lang",[x.get("id") for x in g("P407") if isinstance(x,dict)][:2])
r=get("https://www.youtube.com/feeds/videos.xml?channel_id=UCNye-wNBqNL5ZzHSJj3l8Bg"); print("yt rss",len(r), r[:300])
