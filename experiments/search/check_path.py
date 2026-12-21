from network_path import choose,open_request
import time,json
host='api.github.com'
def route(proxy=None,addresses=()):
 return choose(host,settings=lambda:{'https':proxy} if proxy else {},lookup=lambda *_a,**_k:[(0,0,0,0,(ip,443)) for ip in addresses])
def deny(f):
 try:f()
 except (OSError,ValueError):return
 raise AssertionError
deny(lambda:open_request(host,approved=False,deadline=time.monotonic()+1))
deny(lambda:choose('localhost'))
assert route('http://127.0.0.1:7897').mode=='system_proxy'
deny(lambda:route())
deny(lambda:route(addresses=('198.18.0.104',)))
deny(lambda:route(addresses=('8.8.8.8','192.168.1.2')))
assert route(addresses=('8.8.8.8',)).mode=='direct'
assert route('http://127.0.0.1:8888').port==8888
deny(lambda:route('http://unrecognized.local:8888'))
print(json.dumps({'simulated_policy_checks':9,'actual_route':choose(host).mode,'hotspot_tested':False}))
