"""USB-local Nano console, independent of the raw-gadget upstream WebUI."""
import argparse
from http.server import BaseHTTPRequestHandler,ThreadingHTTPServer
import json
from pathlib import Path
import secrets
from urllib.parse import urlsplit

from nano_backend import Console
from visual_radar import VisualRadar

STATIC=Path(__file__).with_name('nano_static')


def handler(console,token,visual=None):
    class Handler(BaseHTTPRequestHandler):
        def permitted_host(self):
            host=self.headers.get('Host','')
            return host in (f'192.168.55.1:{self.server.server_port}',f'127.0.0.1:{self.server.server_port}',f'localhost:{self.server.server_port}')

        def send(self,status,body,content='application/json; charset=utf-8'):
            data=body if isinstance(body,bytes) else json.dumps(body,ensure_ascii=False).encode()
            self.send_response(status);self.send_header('Content-Type',content)
            self.send_header('Content-Length',str(len(data)));self.send_header('Cache-Control','no-store')
            self.send_header('X-Content-Type-Options','nosniff')
            self.send_header('Content-Security-Policy',"default-src 'self'; style-src 'self'; script-src 'self'; frame-ancestors 'none'")
            self.end_headers();self.wfile.write(data)

        def do_GET(self):
            if not self.permitted_host():return self.send(403,{'error':'不允许的访问地址'})
            path=urlsplit(self.path).path
            if path=='/api/state':return self.send(200,console.state())
            if path=='/api/visual-radar':
                return self.send(200,visual.state() if visual else {'game':None,'mask':0})
            if path=='/download/display-link.zip':
                bundle=console.pc_client_path()
                if not bundle.is_file():return self.send(404,{'error':'电脑端便携包尚未生成'})
                stat=bundle.stat()
                self.send_response(200)
                self.send_header('Content-Type','application/zip')
                self.send_header('Content-Disposition',f'attachment; filename="{bundle.name}"')
                self.send_header('Content-Length',str(stat.st_size))
                self.send_header('Cache-Control','no-store')
                self.send_header('X-Content-Type-Options','nosniff')
                self.end_headers()
                with bundle.open('rb') as stream:
                    for chunk in iter(lambda:stream.read(262144),b''):
                        self.wfile.write(chunk)
                return
            files={'/':('index.html','text/html; charset=utf-8'),'/app.js':('app.js','text/javascript; charset=utf-8'),'/style.css':('style.css','text/css; charset=utf-8')}
            files['/recoil.js']=('recoil.js','text/javascript; charset=utf-8')
            if path not in files:return self.send(404,{'error':'页面不存在'})
            name,mime=files[path];data=(STATIC/name).read_bytes()
            if path=='/':data=data.replace(b'__CSRF__',token.encode())
            return self.send(200,data,mime)

        def do_POST(self):
            if not self.permitted_host() or self.headers.get('X-Nano-CSRF')!=token:return self.send(403,{'error':'请求验证失败，请刷新页面'})
            origin=self.headers.get('Origin')
            if origin and origin!='http://'+self.headers['Host']:return self.send(403,{'error':'不允许跨站操作'})
            if urlsplit(self.path).path!='/api/action':return self.send(404,{'error':'接口不存在'})
            try:
                length=int(self.headers.get('Content-Length','0'))
                if not 0<length<=65536:raise ValueError('请求大小不合法')
                request=json.loads(self.rfile.read(length))
                if not isinstance(request,dict):raise ValueError('请求格式不正确')
                result=console.action(request)
                self.send(200,result)
            except (ValueError,KeyError,TypeError,OSError) as error:self.send(400,{'error':str(error)})
            except Exception:self.send(500,{'error':'操作未完成，请查看设备日志'})
        def log_request(self, code='-', size='-'):
            if self.path != '/api/visual-radar' or str(code) != '200':
                super().log_request(code,size)
    return Handler


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('--bind',default='192.168.55.1');parser.add_argument('--port',type=int,default=8765)
    args=parser.parse_args()
    console=Console();console.start_telemetry()
    visual=None
    try:
        visual=VisualRadar()
    except OSError as error:
        print(f'Visual radar unavailable: {error}',flush=True)
    server=ThreadingHTTPServer((args.bind,args.port),handler(console,secrets.token_hex(24),visual))
    print(f'Nano console http://{args.bind}:{args.port}',flush=True)
    server.serve_forever()


if __name__=='__main__':main()
