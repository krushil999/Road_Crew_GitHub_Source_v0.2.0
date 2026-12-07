import base64
import http.client
import json
import threading
import time
import unittest
from unittest.mock import patch

import server
from server import Handler, LOCK, ROOMS, PrivateServer, purge

class Convoy(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server=PrivateServer(('127.0.0.1',0),Handler)
        threading.Thread(target=cls.server.serve_forever,daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()

    def setUp(self):
        with LOCK:
            ROOMS.clear()
            server.HAZARD_RATES.clear()
            LOCK.notify_all()

    def request(self, path, data=None, token=None, headers=None, raw=None):
        c=http.client.HTTPConnection('127.0.0.1',self.server.server_port,timeout=4)
        headers=dict(headers or {})
        if token:
            headers['Authorization']='Bearer '+token
        if data is not None:
            headers.setdefault('Content-Type','application/json')
        is_post = data is not None or raw is not None
        c.request('POST' if is_post else 'GET',path,raw if raw is not None else json.dumps(data) if is_post else None,headers)
        r=c.getresponse()
        return c,r

    def call(self, path, data=None, token=None, headers=None, raw=None):
        c,r=self.request(path,data,token,headers,raw)
        try:
            with r:
                body=r.read()
                return r.status,json.loads(body) if 'json' in r.getheader('Content-Type','') else body
        finally:
            c.close()

    def watch(self, path, token):
        c,res=self.request(path,token=token)
        self.addCleanup(c.close)
        self.addCleanup(res.close)
        self.assertEqual(res.status,200)
        def event():
            while True:
                line=res.readline()
                if not line:
                    self.fail('Stream closed unexpectedly')
                if line.startswith(b'data: '):
                    return json.loads(line[6:])
        return event

    def room(self,name='Lead'):
        status, h=self.call('/api/create',{'name':name,'title':'Test drive','meeting':'North gate','hours':4})
        self.assertEqual(status,201)
        self.assertNotEqual(h['code'],h['invite'])
        return h, '/api/'+h['code']+'/'

    def add(self,invite,name):
        status,g=self.call('/api/join',{'name':name,'code':invite})
        self.assertEqual(status,200)
        self.assertTrue(g['pending'])
        self.assertNotIn('invite',g)
        return g

    def test_two_phones_private_push_lifetime_voice(self):
        self.assertIn(b'Road Crew',self.call('/')[1])
        h, base=self.room()
        self.assertEqual(self.call(base+'state')[0],401)
        self.assertEqual(self.call(base+'events')[0],401)
        self.assertEqual(self.call('/api/join',{'name':'X','code':h['code']})[0],404)
        host=self.watch(base+'events',h['token'])
        self.assertEqual(host()['pendingMembers'],[])
        g=self.add(h['invite'],'Tail')
        guest=self.watch(base+'events',g['token'])
        self.assertEqual(guest(),{'pending':True})
        self.assertEqual(self.call(base+'state',token=g['token']),(200,{'pending':True}))
        waiting=host()
        self.assertEqual(len(waiting['members']),1)
        self.assertEqual(waiting['pendingMembers'],[{'id':g['id'],'name':'Tail'}])
        self.assertEqual(self.call(base+'location',{'lat':21.2,'lng':72.85},g['token'])[0],403)
        self.assertEqual(self.call(base+'approve',{'id':g['id']},g['token'])[0],403)
        self.assertEqual(self.call(base+'approve',{'id':g['id']},h['token'])[0],200)
        self.assertEqual(len(host()['members']),2)
        guest_state=guest()
        self.assertEqual(len(guest_state['members']),2)
        self.assertNotIn('invite',guest_state)
        self.assertNotIn('pendingMembers',guest_state)
        self.assertEqual(self.call(base+'rotate',{},g['token'])[0],403)
        self.assertEqual(self.call(base+'end',{},g['token'])[0],403)
        self.assertEqual(self.call(base+'location',{'lat':100,'lng':10},g['token'])[0],400)
        self.assertEqual(self.call(base+'location',{'lat':21.2,'lng':72.85},g['token'])[0],200)
        self.assertAlmostEqual(host()['members'][1]['loc']['lat'],21.2)
        self.assertEqual(self.call(base+'stop',{},g['token'])[0],200)
        self.assertIsNone(host()['members'][1]['loc'])
        self.assertEqual(self.call(base+'location',{'lat':21.3,'lng':72.85},g['token'])[0],429)
        blob=b'mock bytes for transport'
        self.assertEqual(self.call(base+'voice',{'mime':'audio/webm','audio':base64.b64encode(blob).decode()},g['token'])[0],200)
        path=base+'voice/'+host()['voices'][0]['id']
        self.assertEqual(self.call(path)[0],401)
        self.assertEqual(self.call(path,token=h['token']),(200,blob))
        self.assertEqual(self.call(base+'remove',{'id':g['id']},h['token'])[0],200)
        state=host()
        self.assertEqual(len(state['members']),1)
        self.assertEqual(state['voices'],[])
        while guest() is not None:
            pass
        self.assertEqual(self.call(base+'state',token=g['token'])[0],401)
        self.assertEqual(self.call(base+'end',{},h['token'])[0],200)
        self.assertIsNone(host())
        self.assertEqual(self.call('/api/join',{'name':'X','code':h['invite']})[0],404)

    def test_reject_rotate_revoke_and_expire(self):
        h,base=self.room()
        g=self.add(h['invite'],'Tail')
        guest=self.watch(base+'events',g['token'])
        self.assertEqual(guest(),{'pending':True})
        self.assertEqual(self.call(base+'reject',{'id':g['id']},h['token'])[0],200)
        self.assertIsNone(guest())
        pending=self.add(h['invite'],'B')
        status,rotated=self.call(base+'rotate',{},h['token'])
        self.assertEqual(status,200)
        self.assertNotEqual(h['invite'],rotated['invite'])
        self.assertEqual(self.call(base+'state',token=pending['token'])[0],401)
        self.assertEqual(self.call('/api/join',{'name':'X','code':h['invite']})[0],404)
        c=self.add(rotated['invite'],'C')
        self.assertEqual(self.call(base+'approve',{'id':c['id']},h['token'])[0],200)
        self.assertEqual(self.call(base+'revoke',{},h['token']),(200,{'ok':True,'invite':None}))
        self.assertEqual(self.call('/api/join',{'name':'X','code':rotated['invite']})[0],404)
        self.assertEqual(len(self.call(base+'state',token=c['token'])[1]['members']),2)
        with LOCK:
            room=ROOMS[h['code']]
            purge(room['ends']+1)
            self.assertNotIn(h['code'],ROOMS)

    def test_host_key_origin_and_body_bounds(self):
        payload={'name':'Lead','title':'Road trip','hours':4}
        with patch.object(server,'HOST_KEY','a long test key which is not a secret'), patch.object(server,'PUBLIC_ORIGIN','https://road-crew.example'):
            self.assertEqual(self.call('/api/version')[1],{'version':2,'hostKeyRequired':True})
            self.assertEqual(self.call('/api/create',payload)[0],403)
            self.assertEqual(self.call('/api/create',payload|{'hostKey':'incorrect'})[0],403)
            correct=payload|{'hostKey':server.HOST_KEY}
            self.assertEqual(self.call('/api/create',correct,headers={'Origin':'https://wrong.example'})[0],403)
            self.assertEqual(self.call('/api/create',correct,headers={'Sec-Fetch-Site':'cross-site'})[0],403)
            self.assertEqual(self.call('/api/create',correct,headers={'Origin':server.PUBLIC_ORIGIN,'Sec-Fetch-Site':'same-origin'})[0],201)
        self.assertEqual(self.call('/api/create',raw=b'{"title":"' + b'X'*4096 + b'"}',headers={'Content-Type':'application/json'})[0],413)

    def test_pending_timeout(self):
        h,base=self.room()
        g=self.add(h['invite'],'Pending')
        with LOCK:
            purge(time.time()+server.PENDING_TTL+2)
        self.assertEqual(self.call(base+'state',token=g['token'])[0],401)
        self.assertEqual(self.call(base+'state',token=h['token'])[1]['pendingMembers'],[])

if __name__ == '__main__':
    unittest.main()
