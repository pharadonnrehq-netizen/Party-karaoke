import os,re,json,sqlite3,hashlib,secrets,queue,threading,urllib.parse,urllib.request
from http.server import ThreadingHTTPServer,BaseHTTPRequestHandler
from pathlib import Path
from datetime import datetime,timezone
import qrcode
from qrcode.image.svg import SvgPathImage

ROOT=Path(__file__).parent; DB=Path(os.getenv('KARAOKE_DB','/app/data/karaoke.sqlite3')); PORT=int(os.getenv('PORT','8080'))
LOCK=threading.RLock(); SUBS={}; ROOM=re.compile(r'^[A-Z2-9]{5,8}$')
def connect():
 DB.parent.mkdir(parents=True,exist_ok=True); c=sqlite3.connect(DB,timeout=20); c.row_factory=sqlite3.Row; return c
def init():
 with connect() as c:
  c.executescript('''CREATE TABLE IF NOT EXISTS rooms(id TEXT PRIMARY KEY,name TEXT,host_hash TEXT,current TEXT,is_playing INTEGER DEFAULT 0,closed INTEGER DEFAULT 0,created TEXT); CREATE TABLE IF NOT EXISTS songs(id TEXT PRIMARY KEY,room TEXT,video TEXT,title TEXT,nick TEXT,position INTEGER,added TEXT);''')
def snap(code):
 with LOCK,connect() as c:
  r=c.execute('SELECT * FROM rooms WHERE id=?',(code,)).fetchone()
  if not r:return None
  current=json.loads(r['current']) if r['current'] else None
  q=[dict(x) for x in c.execute('SELECT id,video,title,nick,position FROM songs WHERE room=? ORDER BY position',(code,))]
  return {'id':r['id'],'name':r['name'],'current':current,'queue':q,'isPlaying':bool(r['is_playing']),'closed':bool(r['closed'])}
def emit(code):
 data=json.dumps(snap(code),ensure_ascii=False)
 with LOCK: targets=list(SUBS.get(code,[]))
 for q in targets:
  try:q.put_nowait(data)
  except queue.Full:
   try:q.get_nowait();q.put_nowait(data)
   except Exception:pass
def vid(url):
 try:
  u=urllib.parse.urlparse(url.strip()); h=u.netloc.lower().split(':')[0]; v=''
  if h in ('youtu.be','www.youtu.be'):v=u.path.strip('/').split('/')[0]
  elif h.endswith('youtube.com') or h.endswith('youtube-nocookie.com'):
   if u.path=='/watch':v=urllib.parse.parse_qs(u.query).get('v',[''])[0]
   elif u.path.startswith(('/embed/','/shorts/','/live/')):v=u.path.split('/')[2]
  return v if re.fullmatch(r'[A-Za-z0-9_-]{11}',v or '') else None
 except:return None
def title_for(v):
 try:
  req=urllib.request.Request('https://www.youtube.com/oembed?url='+urllib.parse.quote('https://www.youtube.com/watch?v='+v,safe='')+'&format=json',headers={'User-Agent':'Mozilla/5.0'})
  with urllib.request.urlopen(req,timeout=3) as r:return json.loads(r.read()).get('title') or 'YouTube video'
 except:return 'YouTube video'
class H(BaseHTTPRequestHandler):
 def log_message(self,*a):pass
 def out(self,status,obj,typ='application/json; charset=utf-8'):
  b=obj if isinstance(obj,bytes) else json.dumps(obj,ensure_ascii=False).encode();self.send_response(status);self.send_header('Content-Type',typ);self.send_header('Content-Length',str(len(b)));self.send_header('Cache-Control','no-store');self.send_header('X-Content-Type-Options','nosniff');self.end_headers();self.wfile.write(b)
 def body(self):
  try:return json.loads(self.rfile.read(min(int(self.headers.get('Content-Length',0)),20000)) or b'{}')
  except:return {}
 def auth(self,code,d):
  t=self.headers.get('Authorization','').removeprefix('Bearer ') or d.get('hostToken','')
  with connect() as c:r=c.execute('SELECT host_hash FROM rooms WHERE id=?',(code,)).fetchone()
  return bool(r and secrets.compare_digest(r['host_hash'],hashlib.sha256(t.encode()).hexdigest()))
 def do_GET(self):
  p=urllib.parse.urlparse(self.path).path
  if p=='/healthz':return self.out(200,{'ok':True})
  if p in ('/','/index.html') or p.startswith(('/host/','/r/')):
   b=(ROOT/'public/index.html').read_bytes();return self.out(200,b,'text/html; charset=utf-8')
  if p.startswith('/api/rooms/'):
   a=p.strip('/').split('/');code=a[2] if len(a)>2 else ''
   if not ROOM.fullmatch(code):return self.out(400,{'error':'รหัสห้องไม่ถูกต้อง'})
   if len(a)>3 and a[3]=='qr.svg':
    target=f'{self.headers.get("X-Forwarded-Proto","https")}://{self.headers.get("Host")}/r/{code}';img=qrcode.make(target,image_factory=SvgPathImage);buf=__import__('io').BytesIO();img.save(buf);return self.out(200,buf.getvalue(),'image/svg+xml')
   if len(a)>3 and a[3]=='events':
    q=queue.Queue(4)
    with LOCK:SUBS.setdefault(code,[]).append(q)
    self.send_response(200);self.send_header('Content-Type','text/event-stream');self.send_header('Cache-Control','no-cache');self.send_header('Connection','keep-alive');self.end_headers()
    try:
     q.put(json.dumps(snap(code),ensure_ascii=False))
     while True:
      try:d=q.get(timeout=15);self.wfile.write(('event: state\ndata: '+d+'\n\n').encode())
      except queue.Empty:self.wfile.write(b': keepalive\n\n')
      self.wfile.flush()
    except:pass
    finally:
     with LOCK:
      if q in SUBS.get(code,[]):SUBS[code].remove(q)
    return
   s=snap(code)
   if not s:return self.out(404,{'error':'ไม่พบห้องนี้'})
   if s['closed']:return self.out(410,{'error':'ห้องนี้ปิดแล้ว'})
   return self.out(200,s)
  if p.startswith('/assets/'):
   f=ROOT/'public'/Path(p).name
   if f.exists():return self.out(200,f.read_bytes(),'text/css; charset=utf-8' if f.suffix=='.css' else 'application/javascript; charset=utf-8')
  return self.out(404,{'error':'not found'})
 def do_POST(self):
  p=urllib.parse.urlparse(self.path).path;d=self.body()
  if p=='/api/rooms':
   name=str(d.get('name') or 'New Year Party')[:50];code=''.join(secrets.choice('ABCDEFGHJKLMNPQRSTUVWXYZ23456789') for _ in range(6));token=secrets.token_urlsafe(24)
   with connect() as c:c.execute('INSERT INTO rooms(id,name,host_hash,created) VALUES(?,?,?,?)',(code,name,hashlib.sha256(token.encode()).hexdigest(),datetime.now(timezone.utc).isoformat()))
   base=f'{self.headers.get("X-Forwarded-Proto","https")}://{self.headers.get("Host")}'
   return self.out(201,{'id':code,'hostToken':token,'hostUrl':base+'/host/'+code,'guestUrl':base+'/r/'+code})
  a=p.strip('/').split('/')
  if len(a)<4 or a[:2]!=['api','rooms'] or not ROOM.fullmatch(a[2]):return self.out(404,{'error':'not found'})
  code,action=a[2],a[3]
  if action=='songs':
   s=snap(code)
   if not s or s['closed']:return self.out(404,{'error':'ไม่พบห้องหรือห้องปิดแล้ว'})
   v=vid(str(d.get('url','')))
   if not v:return self.out(400,{'error':'กรุณาใส่ลิงก์ YouTube ที่ถูกต้อง'})
   title=title_for(v);sid=secrets.token_hex(8);nick=str(d.get('nickname') or 'เพื่อน')[:24]
   with LOCK,connect() as c:
    n=c.execute('SELECT COUNT(*) FROM songs WHERE room=?',(code,)).fetchone()[0]
    if n>=100:return self.out(429,{'error':'คิวเต็มแล้ว'})
    c.execute('INSERT INTO songs(id,room,video,title,nick,position,added) VALUES(?,?,?,?,?,?,?)',(sid,code,v,title,nick,n+1,datetime.now(timezone.utc).isoformat()))
    if not s['current']:
     cur={'id':sid,'video':v,'title':title,'nick':nick};c.execute('DELETE FROM songs WHERE id=?',(sid,));c.execute('UPDATE rooms SET current=?,is_playing=1 WHERE id=?',(json.dumps(cur,ensure_ascii=False),code))
   emit(code);return self.out(201,{'ok':True,'room':snap(code)})
  if action=='control':
   if not self.auth(code,d):return self.out(403,{'error':'เฉพาะเจ้าของห้องเท่านั้น'})
   act=d.get('action')
   with LOCK,connect() as c:
    r=c.execute('SELECT * FROM rooms WHERE id=?',(code,)).fetchone()
    if not r:return self.out(404,{'error':'ไม่พบห้อง'})
    if act=='pause':c.execute('UPDATE rooms SET is_playing=0 WHERE id=?',(code,))
    elif act=='play':c.execute('UPDATE rooms SET is_playing=1 WHERE id=?',(code,))
    elif act=='next':
     row=c.execute('SELECT * FROM songs WHERE room=? ORDER BY position LIMIT 1',(code,)).fetchone();cur=json.dumps({'id':row['id'],'video':row['video'],'title':row['title'],'nick':row['nick']},ensure_ascii=False) if row else None
     if row:c.execute('DELETE FROM songs WHERE id=?',(row['id'],))
     c.execute('UPDATE rooms SET current=?,is_playing=? WHERE id=?',(cur,1 if row else 0,code))
     for i,x in enumerate(c.execute('SELECT id FROM songs WHERE room=? ORDER BY position',(code,)).fetchall(),1):c.execute('UPDATE songs SET position=? WHERE id=?',(i,x['id']))
    elif act=='close':c.execute('UPDATE rooms SET closed=1,current=NULL,is_playing=0 WHERE id=?',(code,));c.execute('DELETE FROM songs WHERE room=?',(code,))
    else:return self.out(400,{'error':'คำสั่งไม่ถูกต้อง'})
   emit(code);return self.out(200,{'ok':True,'room':snap(code)})
  return self.out(404,{'error':'not found'})
def main():
 init();ThreadingHTTPServer(('0.0.0.0',PORT),H).serve_forever()
if __name__=='__main__':main()
