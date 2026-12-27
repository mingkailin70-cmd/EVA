from unittest import TestCase
from unittest.mock import patch
import public_web as web
from ports.web.web_session import WebTools

class NetworkRecovery(TestCase):
 def test_route_changed_before_send_revokes_exact_ticket(self):
    route=[1]
    with patch.object(web,"network",lambda:route[0]),patch.object(web,"fetch") as fetch:
       tool=WebTools();old=tool.prepare("owner",("public fixture",),())
       route[0]=2
       with self.assertRaisesRegex(PermissionError,"network_changed_reconfirm"):
          tool.confirm("owner",old)
       route[0]=1
       with self.assertRaisesRegex(PermissionError,"invalid_confirmation"):
          tool.confirm("owner",old)
       newer=tool.prepare("owner",("public fixture",),())
       self.assertNotEqual(old["id"],newer["id"])
       tool.confirm("owner",newer)
       fetch.assert_not_called()
 def test_wrong_owner_cannot_revoke_ticket(self):
    route=[1]
    with patch.object(web,"network",lambda:route[0]):
       tool=WebTools();old=tool.prepare("owner",("public fixture",),())
       route[0]=2
       with self.assertRaisesRegex(PermissionError,"invalid_confirmation"):
          tool.confirm("other",old)
       route[0]=1
       self.assertEqual(tool.confirm("owner",old)["id"],old["id"])
