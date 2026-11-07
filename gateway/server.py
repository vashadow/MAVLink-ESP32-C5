"""Loopback fleet dashboard, draft inventory management and optional UDP routing."""
import argparse
import hmac
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import secrets
import threading
from fleet import Fleet, load_devices
from inventory import InventoryManager, InventoryError, ConflictError


class GatewayHTTPServer(ThreadingHTTPServer):
    """Bound local HTTP work so stalled clients cannot create unlimited threads."""
    daemon_threads = True

    def __init__(self, *args, **kwargs):
        self.request_slots = threading.BoundedSemaphore(16)
        super().__init__(*args, **kwargs)

    def process_request(self, request, client_address):
        if not self.request_slots.acquire(blocking=False):
            self.shutdown_request(request)
            return
        try:
            super().process_request(request, client_address)
        except BaseException:
            self.request_slots.release()
            raise

    def process_request_thread(self, request, client_address):
        try:
            super().process_request_thread(request, client_address)
        finally:
            self.request_slots.release()


def make_server(fleet, port=8090, management=None, read_only=False, simulation=False):
    html = Path(__file__).with_name('index.html').read_bytes()
    if simulation:
        html = html.replace(b'<h1>MAVLink Fleet Gateway</h1>', b'<h1>SIMULATION ONLY - Fleet Gateway</h1><p>Isolated loopback lab. Synthetic drones. Inventory and firmware writes are disabled.</p>')
    token = secrets.token_urlsafe(32)

    class Handler(BaseHTTPRequestHandler):
        def setup(self):
            self.request.settimeout(5)
            super().setup()

        def allowed_host(self):
            return self.headers.get('Host', '') in (
                f'127.0.0.1:{self.server.server_port}', f'localhost:{self.server.server_port}')

        def send_body(self, code, body, content_type='application/json'):
            self.send_response(code)
            self.send_header('Content-Type', content_type)
            self.send_header('Content-Length', str(len(body)))
            self.send_header('Cache-Control', 'no-store')
            self.send_header('X-Content-Type-Options', 'nosniff')
            self.send_header('Content-Security-Policy', "default-src 'self'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; frame-ancestors 'none'; form-action 'self'")
            self.end_headers()
            self.wfile.write(body)

        def json_reply(self, code, value):
            self.send_body(code, json.dumps(value, allow_nan=False).encode())

        def do_GET(self):
            if not self.allowed_host():
                self.json_reply(403, {'error':'Local gateway host required.'})
                return
            path = self.path.split('?', 1)[0]
            if path == '/':
                self.send_body(200, html, 'text/html; charset=utf-8')
            elif path == '/api/v1/devices':
                self.json_reply(200, fleet.snapshot())
            elif management and path == '/api/v1/discovery':
                self.json_reply(200, management.discovery.snapshot())
            elif management and path == '/api/v1/health':
                self.json_reply(200, management.health.snapshot())
            elif management and path == '/api/v1/session':
                self.json_reply(200, {'token':token})
            elif management and path == '/api/v1/firmware':
                self.json_reply(200, management.updates.snapshot())
            elif management and path == '/api/v1/inventory':
                self.json_reply(200, management.inventory())
            else:
                self.json_reply(404, {'error':'Not found.'})

        def do_POST(self):
            if read_only:
                self.json_reply(403, {'error':'Simulation dashboard is read-only.'})
                return
            if management is None:
                self.send_error(501)
                return
            if not self.allowed_host() or not hmac.compare_digest(self.headers.get('X-Gateway-Token','').encode(), token.encode()):
                self.json_reply(403, {'error':'Reload the local dashboard before making changes.'})
                return
            origin = self.headers.get('Origin')
            if origin and origin != 'http://' + self.headers['Host']:
                self.json_reply(403, {'error':'Same-origin request required.'})
                return
            try:
                path = self.path.split('?', 1)[0]
                if path == '/api/v1/firmware/image':
                    from firmware import MAX_IMAGE
                    length = int(self.headers.get('Content-Length', '0'))
                    if self.headers.get('Content-Type') != 'application/octet-stream' or self.headers.get('Transfer-Encoding') or not 288 <= length <= MAX_IMAGE:
                        raise InventoryError('Send an application .bin with a fixed length up to 2 MiB.')
                    self.connection.settimeout(30)
                    data = self.rfile.read(length)
                    if len(data) != length:
                        raise InventoryError('Incomplete firmware upload.')
                    try:
                        result = management.updates.stage(data)
                    except ValueError as error:
                        if isinstance(error, ConflictError):
                            raise
                        raise InventoryError(str(error)) from None
                    self.json_reply(200, result)
                    return
                if self.headers.get('Content-Type') != 'application/json' or self.headers.get('Transfer-Encoding'):
                    raise InventoryError('Send JSON with a fixed content length.')
                length = int(self.headers.get('Content-Length','0'))
                if not 0 < length <= 262144:
                    raise InventoryError('Invalid request size.')
                self.connection.settimeout(5)
                raw = self.rfile.read(length)
                if len(raw) != length:
                    raise InventoryError('Incomplete request.')
                body = json.loads(raw)
                if not isinstance(body, dict):
                    raise InventoryError('Invalid request.')
                path = self.path.split('?', 1)[0]
                if path == '/api/v1/device/identify':
                    result = management.identify(body.get('id'))
                elif path == '/api/v1/discovery/enable':
                    result = management.discovery.enable(body.get('enabled'))
                elif path == '/api/v1/discovery/pair':
                    result = management.discovery.pair(body.get('id'))
                elif path == '/api/v1/discovery/unpair':
                    result = management.discovery.pair(body.get('id'), unpair=True)
                elif path == '/api/v1/firmware/start':
                    result = management.updates.start(body)
                elif path == '/api/v1/inventory/draft':
                    result = management.save(body)
                elif path == '/api/v1/inventory/discard':
                    result = management.discard(body.get('revision'))
                elif path == '/api/v1/inventory/test':
                    result = management.test(body.get('id'))
                elif path == '/api/v1/inventory/apply':
                    result = management.apply(body.get('revision'))
                else:
                    self.json_reply(404, {'error':'Not found.'})
                    return
                self.json_reply(200, result)
            except ConflictError as error:
                self.json_reply(409, {'error':str(error)})
            except InventoryError as error:
                self.json_reply(400, {'error':str(error)})
            except (ValueError, KeyError, TypeError, RecursionError):
                self.json_reply(400, {'error':'Invalid JSON or inventory request.'})
            except OSError:
                self.json_reply(500, {'error':'Local inventory operation failed. Check file and network availability.'})

        def log_message(self, *_args):
            pass

    return GatewayHTTPServer(('127.0.0.1', port), Handler)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--config', type=Path, required=True)
    parser.add_argument('--port', type=int, default=8090)
    args = parser.parse_args()
    manager = None
    try:
        manager = InventoryManager(args.config)
        server = make_server(manager, args.port, management=manager)
    except (OSError, ValueError, KeyError, TypeError):
        if manager:
            manager.close()
        parser.error('Could not start gateway. Check private inventory, key files and port availability.')
    print(f'Fleet dashboard: http://127.0.0.1:{server.server_port}', flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        manager.close()
        server.server_close()


if __name__ == '__main__':
    main()
