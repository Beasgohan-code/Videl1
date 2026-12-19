"""Synthetic owner-only clone registry summaries; no live worker or MongoDB."""
import copy
from types import SimpleNamespace

import pytest
from tests.harness import FakeClient, FakeMsg, run
from filestore.main_bot.plugins import owner_cmds as commands
from filestore.worker_bot import engine


@pytest.fixture
def capture(monkeypatch):
    docs = []
    async def reply(message, doc, **kwargs): docs.append(doc)
    monkeypatch.setattr(commands.rich, 'reply', reply)
    return docs


def setup(monkeypatch, records, *, workers=None, users=3):
    visible, invalid = commands._registry_view(records)
    async def get_page(page, page_size):
        return visible[(page - 1) * page_size:page * page_size]
    async def count():
        return len(visible)
    async def count_invalid():
        return invalid
    async def profile_counts():
        profiles = {'filestore': 0, 'nobara': 0, 'unsupported': 0}
        for bot in visible:
            profile = bot.get('clone_profile', 'filestore')
            profiles[profile if profile in {'filestore', 'nobara'} else 'unsupported'] += 1
        return {**profiles, 'total': len(visible)}
    async def iter_ids():
        for bot in visible:
            yield bot['_id']
    async def get_users():
        if isinstance(users, Exception): raise users
        return users
    monkeypatch.setattr(commands.main_db, 'get_clone_directory_page', get_page)
    monkeypatch.setattr(commands.main_db, 'count_clone_directory_records', count)
    monkeypatch.setattr(commands.main_db, 'count_invalid_clone_directory_records', count_invalid)
    monkeypatch.setattr(commands.main_db, 'clone_directory_support_counts', profile_counts)
    monkeypatch.setattr(commands.main_db, 'iter_clone_directory_ids', iter_ids)
    monkeypatch.setattr(commands.main_db, 'total_users', get_users)
    class Engine:
        def get_worker(self, bid):
            if workers == 'fail': raise RuntimeError('sensitive-token')
            return object() if bid in (workers or ()) else None
    monkeypatch.setattr(engine, 'worker_engine', Engine())


def rows(doc): return dict(next(block[1] for block in doc.blocks if block[0] == 'table'))


def test_owner_fleet_commands_explain_access_and_allow_owner_groups():
    from pyrogram import StopPropagation, enums

    outsider = FakeMsg('/bots', uid=222)
    with pytest.raises(StopPropagation):
        run(commands.owner_tools_access(FakeClient(), outsider))
    assert outsider.replies and 'owner-only' in outsider.replies[-1].lower()
    assert 'OWNER_ID' in outsider.replies[-1] and 'OWNERS' in outsider.replies[-1]

    owner = FakeMsg('/bots', uid=111)
    assert run(commands.owner_tools_access(FakeClient(), owner)) is None
    assert not owner.replies

    group_check = FakeMsg('/checkbots', uid=111, chat_type=enums.ChatType.SUPERGROUP)
    assert run(commands.owner_tools_group_access(FakeClient(), group_check)) is None
    assert not group_check.replies  # The group handler sends the report to the owner's DM.

    group_stats = FakeMsg('/bots', uid=111, chat_type=enums.ChatType.SUPERGROUP)
    assert run(commands.owner_tools_group_access(FakeClient(), group_stats)) is None
    assert not group_stats.replies

    outsider_group = FakeMsg('/bots', uid=222, chat_type=enums.ChatType.SUPERGROUP)
    with pytest.raises(StopPropagation):
        run(commands.owner_tools_group_access(FakeClient(), outsider_group))


def test_owner_can_run_read_only_check_from_group_but_report_stays_private(monkeypatch):
    from pyrogram import enums
    from core import stream

    async def go():
        from tests.harness import FakeClient

        class Client(FakeClient):
            def __init__(self):
                super().__init__()
                self.dm_targets = []
                self.dm_message = None

            async def send_message(self, chat_id, text, **kwargs):
                self.dm_targets.append(chat_id)
                self.dm_message = FakeMsg(text, uid=0, chat_id=chat_id,
                                          chat_type=enums.ChatType.PRIVATE, client=self)
                return self.dm_message

        class Status:
            def __init__(self, message):
                self.message = message

            async def finish(self, text, **kwargs):
                return await self.message.reply_text(text, **kwargs)

        class Progress:
            def __init__(self, message):
                self.status = Status(message)

            async def __aenter__(self):
                return self.status

            async def __aexit__(self, *exc):
                return False

        client = Client()
        group = FakeMsg('/checkbots', uid=111, chat_type=enums.ChatType.SUPERGROUP,
                        chat_id=-100123, client=client)
        async def fake_check(_client, dm_message, status):
            assert dm_message.chat.id == 111
            await status.finish('PRIVATE-HEALTH-DETAILS')
        monkeypatch.setattr(commands, '_check_bots', fake_check)
        monkeypatch.setattr(stream, 'progress', lambda message, *_a, **_k: Progress(message))

        await commands.check_bots_from_group(client, group)
        assert client.dm_targets == [111]
        assert client.dm_message.replies == ['PRIVATE-HEALTH-DETAILS']
        assert group.replies == ['🔒 Clone health report sent to your private chat.']
        assert 'PRIVATE-HEALTH-DETAILS' not in str(group.replies)

        repair = FakeMsg('/check fix', uid=111, chat_type=enums.ChatType.SUPERGROUP,
                         chat_id=-100123, client=client)
        await commands.check_bots_from_group(client, repair)
        assert len(client.dm_targets) == 1
        assert 'private chat' in repair.replies[-1]

    run(go())


def test_owner_button_actions_get_semantic_colours():
    from core import botapi

    assert botapi.style_for('Open clone', 'dashboard_123') == 'primary'
    assert botapi.style_for('Delete clone', 'delete_bot_123') == 'danger'
    assert botapi.style_for('Create clone', 'create_bot') == 'success'
    markup = commands._directory_keyboard(2, 3)
    assert [button.callback_data for button in markup.inline_keyboard[0]] == ['ownerbots:1', None, 'ownerbots:3']
    assert [button.style.name.lower() for button in markup.inline_keyboard[0]] == ['primary', 'default', 'success']
    assert commands.rich.markup_ok(markup)


def test_stats_break_down_registry_modes_without_claiming_live_state(monkeypatch, capture):
    docs = [
        {'_id':10,'owner_id':1,'bot_username':'filestore_bot','is_active':True},
        {'_id':11,'owner_id':1,'clone_profile':'group','is_active':True},
        {'_id':12,'owner_id':1,'clone_profile':'retired-mode','is_active':False},
        {'_id':13,'owner_id':1,'clone_profile':None,'is_active':False},
        {'_id':14,'owner_id':1,'clone_profile':'filestore','is_deleted':True},
        {'_id':16,'owner_id':1,'clone_profile':'nobara','is_active':False},
        {'_id':'SECRET-TOKEN','clone_profile':'group'},
        {'_id':15,'is_deleted':None},
    ]
    original=copy.deepcopy(docs);setup(monkeypatch,docs,workers={10,11},users=9)
    run(commands.platform_stats(FakeClient(),FakeMsg('/clonestats',uid=111)))
    values=rows(capture[-1]);assert values['👥 Registered users']=='9'
    assert values['🤖 Non-deleted clone records']=='5'
    assert values['📁 File Store records']=='1'
    assert values['🛡️ Manager clones']=='1'
    assert values['⚠️ Unsupported legacy modes']=='3'
    assert values['⚠️ Invalid records excluded']=='2' and values['👷 Local clients found']=='2'
    output=capture[-1].classic();assert 'SECRET-TOKEN' not in output and 'not runtime health' in output
    assert 'Music' not in output and docs==original


def test_stats_unavailable_data_never_shows_false_zero_or_secrets(monkeypatch, capture):
    setup(monkeypatch,[{'_id':1,'is_active':True}],workers='fail',users=RuntimeError('sensitive-token'))
    run(commands.platform_stats(FakeClient(),FakeMsg('/clonestats',uid=111)))
    values=rows(capture[-1]);assert values['👥 Registered users']=='Unavailable'
    assert values['👷 Local clients found']=='Unavailable' and 'sensitive-token' not in capture[-1].classic()


def test_directory_pagination_includes_inactive_and_is_read_only(monkeypatch, capture):
    docs=[{'_id':n,'owner_id':4,'bot_username':f'botname_{n}','is_active':n%2==0,
           'clone_profile':'group' if n==16 else 'filestore'} for n in range(31,0,-1)]
    original=copy.deepcopy(docs);setup(monkeypatch,docs,workers={16})
    run(commands.list_all_bots(FakeClient(),FakeMsg('/bots 2',uid=111)))
    doc=capture[-1]; entries=rows(doc);assert doc.sub=='Page 2 of 3' and len(entries)==15
    assert 'botname_16' in str(entries) and 'Unsupported legacy mode' in str(entries)
    assert 'Present here' in str(entries) and 'Marked inactive' in str(entries)
    assert 'not health' in doc.classic() and len(doc.classic())<4096 and docs==original
    run(commands.list_all_bots(FakeClient(),FakeMsg('/bots 999',uid=111)))
    assert capture[-1].sub=='Page 3 of 3' and 'adjusted' in capture[-1].classic()


def test_directory_safe_unknown_values_never_claims_unsupported_records(monkeypatch, capture):
    token='123456:SECRET-TOKEN';docs=[{'_id':1,'owner_id':token,'bot_username':'<script>bad</script>','clone_profile':token,'is_active':'yes'},
                                     {'_id':2,'owner_id':5,'bot_username':'retired_bot','clone_profile':'retired-mode','is_active':False}]
    setup(monkeypatch,docs,workers='fail')
    run(commands.list_all_bots(FakeClient(),FakeMsg('/bots',uid=111)))
    output=capture[-1].classic(); assert token not in output and '<script>' not in output
    assert 'Unsupported legacy mode' in output and 'State unknown' in output and 'Unavailable' in output
    assert 'Music' not in output


def test_directory_empty_does_not_claim_bad_records_absent(monkeypatch,capture):
    setup(monkeypatch,[{'_id':'secret-token'},{'_id':99,'is_deleted':True}])
    run(commands.list_all_bots(FakeClient(),FakeMsg('/bots',uid=111)))
    text=capture[-1].classic();assert '1 invalid record' in text and 'secret-token' not in text


@pytest.mark.parametrize('arg', ['0','-1','1001','1.5','01','9'*5000,'<bad>'])
def test_invalid_page_never_loads_registry(monkeypatch,arg):
    async def fail(): pytest.fail('Invalid pages must not read registry')
    monkeypatch.setattr(commands.main_db,'count_clone_directory_records',fail)
    msg=FakeMsg('/bots '+arg,uid=111);run(commands.list_all_bots(FakeClient(),msg))
    assert msg.replies[-1] == 'Use a page number from 1 to 1000: <code>/bots [page]</code>'


def test_page_cap_is_disclosed(monkeypatch,capture):
    monkeypatch.setattr(commands,'_CLONE_PAGE_SIZE',1)
    setup(monkeypatch,[{'_id':n} for n in range(1,1002)])
    run(commands.list_all_bots(FakeClient(),FakeMsg('/bots 1000',uid=111)))
    assert capture[-1].sub=='Page 1000 of 1001'
    assert 'Pages after 1000 are not available here' in capture[-1].classic()


def test_registry_failures_do_not_leak_or_look_empty(monkeypatch,capture,caplog):
    async def fail(): raise RuntimeError('sensitive-token')
    monkeypatch.setattr(commands.main_db,'clone_directory_support_counts',fail)
    monkeypatch.setattr(commands.main_db,'count_clone_directory_records',fail)
    for callback,text in ((commands.platform_stats,'/clonestats'),(commands.list_all_bots,'/bots')):
        msg=FakeMsg(text,uid=111);run(callback(FakeClient(),msg))
        assert 'unavailable' in msg.replies[-1] and 'sensitive-token' not in msg.replies[-1]
    assert not capture and 'sensitive-token' not in caplog.text


def test_directory_projection_omits_credentials_and_other_fields():
    from filestore.database.main_db import MainDB
    from mongomock_motor import AsyncMongoMockClient
    db=MainDB.__new__(MainDB);db.bots=AsyncMongoMockClient().diagnostics.bots
    record={'_id':123,'owner_id':5,'bot_username':'valid_bot','is_active':True,
            'clone_profile':'group','bot_token_encrypted':'secret-token','session':'secret-session',
            'settings':{'hidden':'secret'}}
    run(db.bots.insert_one(record));result=run(db.get_clone_directory_records())
    assert result == [{key:record[key] for key in ('_id','owner_id','bot_username','is_active','clone_profile')}]
    assert run(db.bots.find_one({'_id':123}))['bot_token_encrypted']=='secret-token'


def test_bounded_directory_page_count_and_file_store_only_counts():
    from bson.int64 import Int64
    from filestore.database.main_db import MainDB
    from mongomock_motor import AsyncMongoMockClient
    db=MainDB.__new__(MainDB);db.bots=AsyncMongoMockClient().diagnostics.bots
    docs=[
        {'_id': Int64(10), 'owner_id': 1, 'bot_username': 'a_bot', 'clone_profile': 'group',
         'is_active': True, 'is_deleted': False, 'bot_token_encrypted': 'secret'},
        {'_id': 11, 'owner_id': 1, 'bot_username': 'b_bot', 'clone_profile': 'filestore',
         'is_active': False},
        {'_id': 12, 'owner_id': 1, 'bot_username': 'c_bot', 'is_active': True},
        {'_id': 13, 'owner_id': 1, 'bot_username': 'd_bot', 'clone_profile': None,
         'is_active': True, 'is_deleted': False},
        {'_id': 14, 'owner_id': 1, 'bot_username': 'e_bot', 'clone_profile': 'retired-mode',
         'is_active': False, 'is_deleted': False},
        {'_id': 15, 'owner_id': 1, 'bot_username': 'f_bot', 'clone_profile': 'nobara',
         'is_active': True, 'is_deleted': False},
        {'_id': 'bad', 'is_deleted': False},
        {'_id': 16, 'is_deleted': True, 'clone_profile': 'group'},
        {'_id': 17, 'is_deleted': None},
        {'_id': 0, 'is_deleted': False},
        {'_id': 18.5, 'is_deleted': False},
    ]
    for doc in docs:
        run(db.bots.insert_one(doc))
    assert run(db.count_clone_directory_records()) == 6
    assert run(db.count_invalid_clone_directory_records()) == 4
    counts = run(db.clone_directory_support_counts())
    assert counts == {'filestore': 2, 'nobara': 1, 'unsupported': 3, 'total': 6}
    page1 = run(db.get_clone_directory_page(1, 4))
    page2 = run(db.get_clone_directory_page(2, 4))
    assert [d['_id'] for d in page1] == [10, 11, 12, 13]
    assert [d['_id'] for d in page2] == [14, 15]
    assert all('bot_token_encrypted' not in d for d in page1 + page2)
    async def collect():
        return [bid async for bid in db.iter_clone_directory_ids()]
    assert run(collect()) == [10, 11, 12, 13, 14, 15]
    assert run(db.count_all_clone_records()) == 11
    assert run(db.count_active_clone_records()) == 4


def test_worst_case_page_remains_bounded_and_complete(monkeypatch,capture):
    docs=[{'_id':(2**63)-n-1,'owner_id':(2**63)-1,'bot_username':'a'*32,
           'clone_profile':'retired-mode','is_active':None} for n in range(15)]
    setup(monkeypatch,docs,workers='fail');run(commands.list_all_bots(FakeClient(),FakeMsg('/bots',uid=111)))
    doc=capture[-1];output=doc.classic()
    assert len(output)<4096 and output.count('Unsupported legacy mode')==15


@pytest.mark.parametrize('callback,text', [(commands.platform_stats, '/clonestats'),
                                         (commands.platform_stats, '/fsstats'),
                                         (commands.list_all_bots, '/bots')])
def test_handler_filter_requires_owner_and_allows_group(callback, text):
    from pyrogram.enums import ChatType
    handler = callback.handlers[0][0]
    client=FakeClient()
    assert run(handler.filters(client, FakeMsg(text, uid=111)))
    assert not run(handler.filters(client, FakeMsg(text, uid=222)))
    assert run(handler.filters(client, FakeMsg(text, uid=111, chat_type=ChatType.SUPERGROUP)))
