import sys,os,json,random,inspect,time; sys.path[:0]=[os.getcwd(),sys.argv[1]]; S=sys.argv[1]
import numpy as np, importlib
from prism.models import *; from prism.storage.l3 import _chunk_page
from chromadb.utils.embedding_functions import DefaultEmbeddingFunction
import lead_data, situ_data
from tests import laya_eval as E
ef=DefaultEmbeddingFunction()
def emb(ts):
    out=[]
    for i in range(0,len(ts),64): out+=[np.asarray(v,dtype=float) for v in ef(ts[i:i+64])]
    a=np.array(out); return a/np.linalg.norm(a,axis=1,keepdims=True)
D="""sourdough starter|Feed it flour and water daily|chess opening for beginners|Try the Italian game|aquarium setup|Cycle the tank for four weeks|knitting a scarf|Cast on thirty stitches|car engine oil|Use 5W-30 every 10000 km|wedding seating chart|Eight guests per table|passport renewal|Book a slot at the seva kendra|podcast microphone|A dynamic mic suits noisy rooms|kitchen renovation|Quartz counters cost more than granite|marathon training|Increase the long run by ten percent|solar panels on the roof|Three kilowatts covers most homes|learning Spanish verbs|Start with the present tense|wall paint colour|Sage green suits a north facing room|company tax filing|The due date is 31 July|electric scooter range|About ninety kilometres per charge|baby sleep schedule|Two naps until fifteen months|photography lens choice|A 50 mm prime for portraits|drone licence|Register on Digital Sky|pottery wheel|Centre the clay first|speech for school assembly|Keep it to three minutes|used car inspection|Check the service record|mechanical keyboard switches|Brown switches are quieter|beekeeping|Inspect the hive every ten days|office chair back pain|Raise the seat so knees are level|fantasy novel plot|The heir hides in the mill|stamp collection value|The 1948 Gandhi set is rare|kubernetes pod restart|The liveness probe times out|React form validation|Use a schema with zod|excel pivot table|Drag region into rows|git merge conflict|Keep both hunks then test|raspberry pi camera|Enable it in raspi-config|wifi router placement|Put it high and central|phone battery drain|Location services run constantly|printer paper jam|Open the rear tray|smart watch strap|Twenty two millimetre width|pilgrimage to Kedarnath|Register online before May|Paris museum passes|The four day pass is cheaper|Ladakh bike permits|Get the inner line permit in Leh|camping stove fuel|Carry two gas canisters|scuba certification|Four open water dives|monsoon trek|Leech socks are essential|cricket bat weight|About 1.2 kilograms|badminton racket string|Twenty four pounds tension|yoga for shoulders|Hold thread the needle|migraine triggers|Skipped meals and bright light|dental braces cost|Ceramic costs more than metal|eye test results|Minus 1.25 in both eyes|vitamin D dose|60000 IU weekly for eight weeks|hearing aid fitting|Two follow up visits|school admission form|Birth certificate and address proof|debate on social media|Open with the youth statistic|physics lab report|Plot period squared against length|chemistry titration|The end point is pale pink|history essay on Ashoka|Focus on the Kalinga edicts|statistics homework|Use a paired t test|piano recital piece|Fur Elise in A minor|sitar repair|The jawari needs filing|dance costume|Red silk with gold border|theatre audition|Learn one comic monologue|street food stall|FSSAI registration is needed|coffee shop menu|Keep it to nine drinks|pickle recipe|Sun dry the lemons for three days|biryani for fifty|Seven kilos of rice|wine pairing dinner|Riesling goes with spice|rental agreement|Eleven months with one month notice|flat interior lighting|Warm white at 2700 kelvin|water purifier|RO is needed above 500 TDS|washing machine noise|Level the feet|air conditioner size|One and a half tons for 180 sq ft|sofa fabric|Performance velvet resists stains|life insurance claim|Submit the death certificate|credit card points|Transfer them to an airline|stock split question|Five shares for each one held|startup pitch deck|Problem slide comes first|logo design brief|Two colours, no gradients|newsletter open rate|Send on Tuesday morning|warehouse shelving|Two hundred kilos per level|freight customs form|Use HS code 8471|farm drip irrigation|Emitters every thirty centimetres|goat vaccination|PPR vaccine once in three years|tractor lease|Pay per hour in harvest season|bird watching list|Hornbills in the early morning|telescope alignment|Point the finder at Polaris|crossword clue|Seven letters ending in E|magic trick|Force the top card|origami crane|Start with a square base""".split("|")
D=[(D[i],D[i+1]) for i in range(0,len(D),2)][:80]; print(len(D),"extra topics")
import textwrap,argparse,json as j,email.message,http.client,logging,subprocess,unittest,decimal,threading,shutil,pathlib,tarfile
docs=[" ".join((inspect.getdoc(o) or "").split()) for m in (textwrap,argparse,j,email.message,http.client,logging,subprocess,unittest,decimal,threading,shutil,pathlib,tarfile) for _,o in inspect.getmembers(m) if inspect.isclass(o) or inspect.isfunction(o)]
docs=" ".join(sorted(set(d for d in docs if len(d)>200)))
rnd=random.Random(1)
def long(text,n=6000):
    s=rnd.randrange(0,len(docs)-n); return text+" "+docs[s:s+n]
def chunks(first,reply,big):
    return _chunk_page(PageBlock(0,0,[Message("user",first),Message("assistant",long(reply) if big else reply)],is_open=False),400,80)
t0=time.time()
rows=[]
for n,TT,cs in (("lead",lead_data.T,[(o,c,t) for o,c,t,*_ in lead_data.C]),("old",E.TOPICS,[(c[1],c[2],c[3]) for c in E.CASES]),("situ",situ_data.T,[(o,c,t) for _,o,c,t,*_ in situ_data.C])):
    R=json.load(open(S+("/situ.json" if n=="situ" else "/lead.json"))); by={r["text"]:r for r in R}
    V={big:{k:emb(chunks(t[1],t[2],big)) for k,t in TT.items()} for big in(0,1)}
    Q=emb([t for *_,t in cs])
    for (o,c,t),q in zip(cs,Q): rows.append((n,by[t],q,V,{k:TT[k][0] for k in TT},o,c))
X={big:[emb(chunks("Help me with "+a,b,big)) for a,b in (D if not big else D[:30])] for big in(0,1)}
print("chunks",{b:sum(len(x) for x in X[b]) for b in X},"docs",len(docs),round(time.time()-t0),"s")
import pickle; out=[]
for big,Ks in((0,(0,10,40,80)),(1,(0,10,30))):
    for K in Ks:
        for n,r,q,V,ids,o,c in rows:
            sim={ids[k]:float((V[big][k]@q).max()) for k in c}
            for i in range(K): sim[1000+i]=float((X[big][i]@q).max())
            out.append(dict(set=n,big=big,K=K,want=r["want"],wid=r["wid"],follow=r["follow"],simopen=float((V[big][o]@q).max()),sim=sim,text=r["text"]))
json.dump(out,open(S+"/scale.json","w"))
