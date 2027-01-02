import pytest
import codex_model_catalog as catalog


def row(model, levels, *, default=False, hidden=False):
    return {'id':model, 'model':model, 'displayName':model.title(), 'hidden':hidden,
            'isDefault':default, 'supportedReasoningEfforts':[{'reasoningEffort':e} for e in levels],
            'defaultReasoningEffort':levels[0] if levels else ''}


def test_model_specific_options_and_catalog_default():
    data = catalog.parse_catalog([
        row('astra',['low','max','ultra','persistent'],default=True),
        row('luna',['low','max']),row('hidden',['ultra'],hidden=True)])
    assert data.efforts() == ('low','max','ultra','persistent')
    assert data.efforts('luna') == ('low','max')
    assert [r[0] for r in data.model_options()] == ['', 'astra', 'luna']
    assert [r[0] for r in data.reasoning_options('luna')] == ['', 'low','max']
    assert data.validate('astra','persistent') == 'persistent'
    with pytest.raises(ValueError,match='does not advertise'):
        data.validate('luna','ultra')
    with pytest.raises(ValueError,match='available catalog'):
        data.validate('missing','')


def test_no_guesses_on_unreported_default_or_reasoning():
    data = catalog.parse_catalog([row('unknown',[])])
    assert data.efforts() == ()
    assert data.reasoning_options('unknown') == [('', 'brain_reasoning_default','Default (model)')]
    with pytest.raises(ValueError,match='not reported'):
        data.validate('unknown','ultra')


def test_read_only_rpc_pagination_and_duplicate_data():
    class Fake:
        calls = []
        def request(self, method, params):
            self.calls.append((method,params))
            if method == "account/read":
                return {"account":{"type":"chatgpt","planType":"pro"}}
            if 'cursor' not in params:
                return {'data':[row('astra',['ultra'],default=True)],'nextCursor':'next'}
            return {'data':[row('astra',['ultra']),row('luna',['max'])],'nextCursor':None}
    fake = Fake()
    result = catalog.read(fake)
    assert result.efforts('luna') == ('max',)
    assert len(result.models)==2
    assert fake.calls == [('account/read',{'refreshToken':False}),('model/list',{'limit':100,'includeHidden':False}),('model/list',{'limit':100,'includeHidden':False,'cursor':'next'})]


def test_bad_catalog_does_not_invent_choices():
    with pytest.raises(ValueError):
        catalog.parse_catalog([None,{}])
    class Fake:
        def request(self, method, params):
            return {'data':[row('astra',['ultra'])], 'nextCursor':'next'}
    with pytest.raises(ValueError,match='pagination'):
        catalog.read(Fake())


def test_cache_isolated_by_cli_and_auth_mode(tmp_path):
    cli = tmp_path / 'codex.exe'
    cli.write_bytes(b'')
    metadata = catalog.parse_catalog([row('astra',['ultra'])])
    assert catalog.cached({}, str(cli)) is None
    catalog.remember(metadata,{},str(cli))
    assert catalog.cached({},str(cli)) is metadata
    assert catalog.cached({'codex_auth':'api_key'},str(cli)) is None


def test_plus_filters_ultra_but_not_max_or_persistent():
    for plan in ('plus',):
        data = catalog.parse_catalog([row('astra',['low','max','ultra','persistent'],default=True)], plan_type=plan)
        assert data.efforts() == ('low','max','persistent')
        options = {key: (loc, text) for key, loc, text in data.reasoning_options()}
        assert options['max'][0] == 'brain_reasoning_max' and 'ultra' not in options
        assert options['persistent'][0] == 'brain_reasoning_persistent_conditional'
        with pytest.raises(ValueError,match=plan.title()):
            data.validate('astra','ultra')


def test_pro_and_unknown_seats_do_not_fabricate_entitlement():
    for plan in ('pro','prolite','promax','business','enterprise',''):
        data = catalog.parse_catalog([row('astra',['max','ultra','persistent'],default=True)], plan_type=plan)
        assert data.efforts() == ('max','ultra','persistent')
        options = {key: loc for key, loc, text in data.reasoning_options()}
        assert options['ultra'] == ('brain_reasoning_ultra' if plan.startswith('pro') else 'brain_reasoning_ultra_conditional')
        assert options['persistent'] == 'brain_reasoning_persistent_conditional'
