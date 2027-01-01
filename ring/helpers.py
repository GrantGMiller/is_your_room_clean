
from typing import Optional, cast


from flask import Flask

from app_types import Application
from ring.user import RingUser


def setup(a: Application):
    global app
    app = a

def get_user(user_id) -> Optional['RingUser']:
    from ring.user import RingUser

    with app.app_context():
        ret = app.db.FindOne(RingUser, id=int(user_id))
        ret = cast(Optional[RingUser], ret)
        return ret

