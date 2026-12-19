"""Regression for actual PyMongo BSON int64 decoding in clone registry records."""
from types import SimpleNamespace
from tests.harness import FakeClient, FakeMsg, FakeQuery, run
from bson import BSON, Int64
from core import ui
from filestore.utils.registry_ids import valid_registry_id
from filestore.main_bot.plugins import clone_lifecycle, my_bots, owner_cmds
from filestore.worker_bot import engine


BOT=2**33+10
OWNER=2**33+5


def decoded():
    row={'_id':BOT, 'owner_id':OWNER, 'is_active':False, 'is_deleted':False,
         'bot_token_encrypted':'secret', 'bot_username':'group_bot', 'clone_profile':'group'}
    record=BSON(BSON.encode(row)).decode()
    assert type(record['_id']) is Int64 and type(record['owner_id']) is Int64
    return record


def test_mongo_bson_id_validation():
    row=decoded();assert valid_registry_id(row['_id']) and valid_registry_id(row['owner_id'])
    for value in [True,False,None,'100',1.0,0,-1,2**63,Int64(-1)]:
        assert not valid_registry_id(value)


def test_owner_dashboard_exposes_start_message_import_and_ownership_transfer(monkeypatch):
    from core import rich

    bot = {
        "_id": 4242, "owner_id": 5, "bot_username": "sample_clone",
        "clone_profile": "filestore", "is_deleted": False, "is_active": True,
        "settings": {}, "shortener": {}, "created_at": None,
    }
    captured = {}

    async def load(bot_id):
        return bot if bot_id == 4242 else None

    async def render(_message, _doc, markup):
        captured["markup"] = markup

    class Worker:
        def get_worker(self, _bot_id):
            return None

    monkeypatch.setattr(my_bots.main_db, "get_bot", load)
    monkeypatch.setattr(my_bots, "_navigation_blocked", lambda _uid: False)
    monkeypatch.setattr(engine, "worker_engine", Worker())
    monkeypatch.setattr(rich, "edit", render)

    query = FakeQuery("dashboard_4242", uid=5)
    run(my_bots.dashboard_callback(FakeClient(), query))
    buttons = {
        button.callback_data: button.text
        for row in captured["markup"].inline_keyboard
        for button in row
    }
    assert buttons["startcfg_4242"] == "📝 sᴛᴀʀᴛ ᴍᴇssᴀɢᴇ"
    assert buttons["transfer_4242"] == "📦 ɪᴍᴘᴏʀᴛ ᴅᴀᴛᴀ"
    assert buttons["xown_4242"] == "👑 ᴛʀᴀɴsꜰᴇʀ ᴏᴡɴᴇʀ"


def test_nobara_dashboard_exposes_start_message_and_owner_transfer(monkeypatch):
    from core import rich

    bot = {
        "_id": 4243, "owner_id": 5, "bot_username": "group_clone",
        "clone_profile": "nobara", "is_deleted": False, "is_active": True,
    }
    captured = {}

    async def load(bot_id):
        return bot if bot_id == 4243 else None

    async def render(_message, _doc, reply_markup=None):
        captured["markup"] = reply_markup

    class Worker:
        def get_worker(self, _bot_id):
            return None

    monkeypatch.setattr(my_bots.main_db, "get_bot", load)
    monkeypatch.setattr(my_bots, "_navigation_blocked", lambda _uid: False)
    monkeypatch.setattr(engine, "worker_engine", Worker())
    monkeypatch.setattr(rich, "edit", render)

    query = FakeQuery("dashboard_4243", uid=5)
    run(my_bots.dashboard_callback(FakeClient(), query))
    buttons = {
        button.callback_data: button.text
        for row in captured["markup"].inline_keyboard
        for button in row
    }
    assert buttons["startcfg_4243"] == "📝 Start message"
    assert buttons["xown_4243"] == "👑 Transfer owner"


def test_manager_clone_start_editor_authorization_is_owner_and_private_only(monkeypatch):
    from filestore.main_bot.plugins import bot_settings

    async def load(bot_id):
        return {
            "_id": bot_id, "owner_id": 5, "clone_profile": "nobara", "is_deleted": False,
        }

    monkeypatch.setattr(bot_settings.main_db, "get_bot", load)
    query = FakeQuery("startcfg_4243", uid=5)
    assert run(bot_settings._verify_start_ownership(query, 4243))["clone_profile"] == "nobara"

    other_user = FakeQuery("startcfg_4243", uid=6)
    assert run(bot_settings._verify_start_ownership(other_user, 4243)) is None
    assert other_user.answers[-1][1] is True


def test_owner_transfer_authorization_supports_manager_clone_profile(monkeypatch):
    from filestore.main_bot.plugins import clone_extras_panel

    async def load(bot_id):
        return {
            "_id": bot_id, "owner_id": 5, "clone_profile": "nobara", "is_deleted": False,
        }

    monkeypatch.setattr(clone_extras_panel.main_db, "get_bot", load)
    query = FakeQuery("xown_4243", uid=5)
    bot = run(clone_extras_panel._owned_for_transfer(query, 4243))
    assert bot["clone_profile"] == "nobara"
    assert not query.answers


def test_owner_transfer_uses_compare_and_set_when_confirmation_is_stale():
    from filestore.database.main_db import MainDB

    async def go():
        db = MainDB()
        await db.add_bot(4333, 5, "enc", "SafeTransferBot", -100)
        assert not await db.transfer_owner(4333, 9, expected_owner=6)
        assert (await db.get_bot(4333))["owner_id"] == 5
        assert await db.transfer_owner(4333, 9, expected_owner=5)
        assert (await db.get_bot(4333))["owner_id"] == 9

    run(go())


def test_retired_profile_dashboard_accepts_decoded_bson_ids(monkeypatch):
    async def go():
        async def load(bot_id): return decoded()
        edits=[]
        async def edit(message,text,markup): edits.append(text)
        monkeypatch.setattr(my_bots.main_db,'get_bot',load)
        monkeypatch.setattr(ui,'smart_edit',edit)
        class Worker:
            def get_worker(self,bid): return None
        monkeypatch.setattr(engine,'worker_engine',Worker())
        q=FakeQuery(f'dashboard_{BOT}',uid=OWNER);await my_bots.dashboard_callback(FakeClient(),q)
        assert edits and f'<code>{BOT}</code>' in edits[-1] and 'Unsupported legacy clone' in edits[-1]
        assert 'will not be started' in edits[-1]
    run(go())


def test_reactivation_accepts_decoded_bson_ids(monkeypatch):
    async def go():
        run_id=[];record=decoded();record["clone_profile"]="filestore"
        async def load(bid): return record
        async def mark(bot): run_id.append((bot['_id'],bot['owner_id']));return True
        class Worker:
            def __init__(self): self.client=None
            def get_worker(self,bid): return self.client
            async def start_worker(self,bot): self.client=object()
        monkeypatch.setattr(clone_lifecycle.main_db,'get_bot',load)
        monkeypatch.setattr(clone_lifecycle.main_db,'reactivate_inactive_if_unchanged',mark)
        monkeypatch.setattr(engine,'worker_engine',Worker())
        q=FakeQuery(f'cl_on_{BOT}',uid=OWNER);await clone_lifecycle.reactivate_cb(FakeClient(),q)
        assert run_id==[(BOT,OWNER)] and 'local client was found' in q.message.edits[-1]
    run(go())


def test_owner_directory_and_health_accept_decoded_bson_ids(monkeypatch):
    record=decoded();record['is_active']=True
    async def load(): return [record]
    async def users(): return 1
    async def get_page(page, page_size): return [record]
    async def count(): return 1
    async def count_invalid(): return 0
    async def profile_counts():
        return {'filestore': 0, 'nobara': 0, 'unsupported': 1, 'total': 1}
    async def iter_ids():
        yield record['_id']
    monkeypatch.setattr(owner_cmds.main_db,'get_clone_directory_records',load)
    monkeypatch.setattr(owner_cmds.main_db,'get_clone_directory_page',get_page)
    monkeypatch.setattr(owner_cmds.main_db,'count_clone_directory_records',count)
    monkeypatch.setattr(owner_cmds.main_db,'count_invalid_clone_directory_records',count_invalid)
    monkeypatch.setattr(owner_cmds.main_db,'clone_directory_support_counts',profile_counts)
    monkeypatch.setattr(owner_cmds.main_db,'iter_clone_directory_ids',iter_ids)
    monkeypatch.setattr(owner_cmds.main_db,'get_all_bots',load)
    monkeypatch.setattr(owner_cmds.main_db,'total_users',users)
    class Worker:
        async def get_me(self): return SimpleNamespace(id=BOT)
    class Engine:
        def get_worker(self,bid): return client
    client=Worker();monkeypatch.setattr(engine,'worker_engine',Engine())
    output=[]
    async def capture(message,doc,**kw): output.append(doc)
    monkeypatch.setattr(owner_cmds.rich,'reply',capture)
    run(owner_cmds.list_all_bots(FakeClient(),FakeMsg('/bots',uid=111)))
    assert str(BOT) in output[-1].classic() and str(OWNER) in output[-1].classic() and 'invalid excluded' in output[-1].classic()
    run(owner_cmds.platform_stats(FakeClient(),FakeMsg('/clonestats',uid=111)))
    assert dict(next(block[1] for block in output[-1].blocks if block[0]=='table'))['⚠️ Unsupported legacy modes']=='1'
    class Status:
        async def finish(self,text,**kwargs):
            self.text=text
            self.reply_markup=kwargs.get('reply_markup')
    status=Status();run(owner_cmds._check_bots(FakeClient(),FakeMsg('/check',uid=111),status))
    assert 'matching identity: <code>1</code>' in status.text
    assert 'Unknown or changed: <code>0</code>' in status.text


def test_reactivation_compare_and_set_with_decoded_int64_values():
    from mongomock_motor import AsyncMongoMockClient
    from filestore.database.main_db import MainDB
    async def go():
        db=MainDB.__new__(MainDB);db.bots=AsyncMongoMockClient().diagnostics.bots
        row=decoded();row["clone_profile"]="filestore";await db.bots.insert_one(row)
        assert await db.reactivate_inactive_if_unchanged(row) is True
        saved=await db.bots.find_one({'_id':BOT});assert saved['is_active'] is True
        assert await db.reactivate_inactive_if_unchanged(row) is False
    run(go())
