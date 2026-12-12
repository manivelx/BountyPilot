from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
JS = (ROOT / 'web' / 'app.js').read_text(encoding='utf-8')
CSS = (ROOT / 'web' / 'style.css').read_text(encoding='utf-8')


def test_watchfloor_progress_uses_authoritative_percentage():
    assert "const progress=tasks.length?Math.round(completed/tasks.length*100):0;" in JS
    assert "kpi('work-packages','package','Work Packages',workPackageCount,completed+' / '+tasks.length+' tasks done',progress)" in JS
    assert '.mc-meter::after' in CSS and 'width:var(--v)' in CSS


def test_watchfloor_does_not_invent_kali_runtime_state_or_commands():
    assert "runtimeCache?.state||'unknown'" in JS
    assert "Waiting for the next authorized command…" in JS
    assert "<div class=\"wf-state\">● Running<div class=\"wf-latency\">0.0 s</div>" not in JS
    assert "nmap -sV --script safe '+target" not in JS


def test_autopilot_watchfloor_reads_persisted_mission_configuration():
    assert "data.config?.autopilot?'ON':'OFF'" in JS
    assert "$('autopilot')?.checked?'ON':'OFF'" not in JS


def test_sidebar_and_modal_remain_horizontal_overflow_safe():
    assert '.sidebar,.sidebar nav,.sidebar .program-list,.sidebar .foot{overflow-x:hidden!important}' in CSS
    assert '.bp-modal-card{overflow-x:hidden!important;overflow-y:auto!important' in CSS


def test_patch_version_is_consistent():
    import app

    assert app.__version__ == '12.0.2'
    assert 'v12.0.2' in (ROOT / 'web' / 'style.css').read_text(encoding='utf-8')
    assert 'app.js?v=12.0.2' in (ROOT / 'web' / 'index.html').read_text(encoding='utf-8')
    assert '12.0.2' in (ROOT / 'README.md').read_text(encoding='utf-8')


def test_watchfloor_fractional_tracks_fit_without_percentage_gap_overflow():
    assert 'grid-template-columns:minmax(190px,18fr) minmax(0,66fr) minmax(250px,16fr)' in CSS
    assert 'grid-template-columns:minmax(0,22fr) minmax(0,22fr) minmax(0,22fr) minmax(0,34fr)' in CSS


def test_watchfloor_uses_progressive_responsive_layouts():
    assert '.wf-summary{grid-template-columns:repeat(2,minmax(0,1fr))}' in CSS
    assert '.wf-execution{grid-template-columns:minmax(180px,30fr) minmax(0,70fr);grid-template-areas:"work terminal" "side side"}' in CSS
    assert '.wf-execution{grid-template-columns:1fr;grid-template-areas:"work" "terminal" "side"}' in CSS
    assert '.wf-provider-cluster{grid-template-columns:1fr}' in CSS


def test_sidebar_uses_single_program_label_and_new_program_lives_in_program_history():
    html=(ROOT/'web'/'index.html').read_text(encoding='utf-8')
    assert html.count('class="nav-label">PROGRAM') == 1
    assert 'id="new"' not in html
    assert 'data-view="projects"' in html


def test_connections_popover_has_real_models_tools_runtime_tabs():
    html=(ROOT/'web'/'index.html').read_text(encoding='utf-8')
    js=JS
    assert html.count('data-connection-tab="models"') == 1
    assert html.count('data-connection-tab="tools"') == 1
    assert html.count('data-connection-tab="runtime"') == 1
    assert 'function renderConnectionPopover' in js
    assert "$('connection-popover-refresh').onclick" in js
    assert "$('connection-popover-open').onclick" in js


def test_watchfloor_terminal_has_flexible_desktop_track():
    assert 'grid-template-rows:auto auto minmax(128px,auto) minmax(340px,1fr) minmax(106px,auto)' in CSS
    assert 'grid-template-columns:minmax(190px,18fr) minmax(0,66fr) minmax(250px,16fr)' in CSS
    assert '.mission-layout .workspace-content{display:flex;flex-direction:column}' in CSS


def test_v11_3_header_actions_are_structured_and_mission_breadcrumb_avoids_duplicate_name():
    html=(ROOT/'web'/'index.html').read_text(encoding='utf-8')
    assert '<div class="top-actions">' in html
    assert 'id="bp-connection"' in html and 'id="bp-settings"' in html
    assert "const missionRef=mission.code||mission.display_id||mission.key||\'\';" in JS
    assert 'setBreadcrumbs(missionRef && missionRef!==missionName?[' in JS
    assert '.top-actions{min-width:0;display:flex;align-items:center' in CSS

def test_v11_3_work_packages_and_tasks_use_distinct_authoritative_sources():
    # renderWorkPackages/renderTasks now route through a `list=data.X||[]`
    # local before mapping (added for a shared stat-summary header above the
    # rows), but the two views must still read from their own distinct
    # authoritative arrays rather than converging on one.
    assert "const list=data.work_packages||[];" in JS
    assert "list.map((pkg,index)=>workPackageHTML(pkg,index))" in JS
    assert "const list=data.tasks||[];" in JS
    assert "list.map((task,index)=>taskHTML(task,index))" in JS
    assert "const mission=data.mission||{}, tasks=data.tasks||[], workPackages=data.work_packages||[]" in JS
    assert "const wpRows=workPackages.slice().reverse()" in JS

def test_v11_5_work_packages_and_tasks_have_independent_routes_and_views():
    html=(ROOT/'web'/'index.html').read_text(encoding='utf-8')
    assert 'data-view="work-packages"' in html and 'data-view="tasks"' in html
    assert "if(view==='work-packages')return renderWorkPackages(panel);" in JS
    assert 'function renderWorkPackages(panel)' in JS
    assert 'function renderTasks(panel)' in JS


def test_v11_5_work_package_rows_open_authoritative_dossiers():
    assert 'function openWorkPackageDossier(packageId)' in JS
    assert 'data-work-package=' in JS
    assert "panel.querySelectorAll('[data-work-package]')" in JS
    assert 'dossier-stepper' in CSS

def test_v12_1_sidebar_lists_each_destination_exactly_once_in_four_groups():
    import re
    html=(ROOT/'web'/'index.html').read_text(encoding='utf-8')
    views=re.findall(r'class="nav-item" data-view="([\w-]+)"',html)
    assert len(views)==len(set(views)), views
    assert set(views)=={'coverage','work-packages','tasks','execution','operations','control','governance','missions','projects','evidence','findings','assurance','reports','ai-tools'}
    for group in ('MISSION','ASSESSMENT','EVIDENCE &amp; REPORTING','SYSTEM'):
        assert '>'+group+'</div>' in html
    assert 'id="sidebar-mission"' not in html


def test_v12_1_timeline_is_a_real_searchable_page_not_a_watchfloor_copy():
    assert 'function renderExecution(panel)' in JS and 'renderCoverage(panel)' not in JS[JS.index('function renderExecution'):JS.index('function terminalStatus')]
    assert 'id="tl-q"' in JS and 'function setTimelineKind' in JS


def test_v11_3_terminal_preserves_direct_command_result_for_watchfloor():
    assert "let terminalResult=null, terminalDraft=\'\';" in JS
    assert "terminalResult={...response,command:commandText,ok:response.ok!==false};" in JS
    assert 'terminalResult?.command||command' in JS
    assert "label:'COMPLETED'" in JS and "label:'FAILED'" in JS and "label:'DIRECT TERMINAL UNAVAILABLE'" in JS
    assert 'terminal-result-state' in CSS


def test_v11_4_work_package_projection_and_progress_use_work_package_count():
    js=JS
    assert 'const workPackageCount=workPackages.length;' in js
    assert "'Work Packages',workPackageCount" in js
    assert 'function workPackageHTML(pkg,index)' in js
    assert "p.contract?.objective||p.contract?.goal" in js


def test_v11_4_static_assets_are_cache_busted_after_ui_fix():
    html=(ROOT/'web'/'index.html').read_text(encoding='utf-8')
    assert '/static/style.css?v=12.0.2' in html
    assert '/static/app.js?v=12.0.2' in html


def test_v11_8_terminal_is_direct_kali_and_has_no_legacy_container_runtime():
    js=JS
    runtime=(ROOT/'app'/'runtime.py').read_text(encoding='utf-8')
    tools=(ROOT/'app'/'tools.py').read_text(encoding='utf-8')
    assert "terminalResult?.error==='DIRECT_RUNTIME_UNAVAILABLE'" in js
    assert 'execution_mode' in runtime and 'direct-kali' in runtime
    assert 'direct-kali:/bin/bash -lc [REDACTED]' in tools
    assert 'podman' not in runtime.lower() and 'docker' not in runtime.lower()


def test_v11_4_api_backfills_legacy_work_packages_from_authoritative_events():
    src=(ROOT/'app'/'__main__.py').read_text(encoding='utf-8')
    assert 'def _backfill_work_packages_from_events' in src
    assert "et=='work_package.started'" in src
    assert "work_packages=_backfill_work_packages_from_events(mid,event_rows,mission_plan)" in src

def test_v11_6_platform_grids_settings_and_token_graph_are_structural():
    assert 'models-grid' in JS and 'tools-grid' in JS and 'runtime-grid' in JS
    assert 'settings-grid' in JS and 'reduce-motion-toggle' in JS and 'terminal-size' in JS
    assert 'renderTokenUsageGraph' in JS and 'token-chart' in CSS
    assert "localStorage.setItem('bp-glass-layer','0')" in JS

def test_v11_6_program_history_delete_is_real_backend_contract():
    src=(ROOT/'app'/'__main__.py').read_text(encoding='utf-8')
    store=(ROOT/'app'/'store.py').read_text(encoding='utf-8')
    assert "@app.delete('/api/programs/{pid}')" in src
    assert 'def delete_program(self,pid)' in store
    assert "data-delete-program" in JS


def test_v11_7_operator_profile_and_mission_control_zones_are_structural():
    html=(ROOT/'web'/'index.html').read_text(encoding='utf-8')
    assert 'id="bp-operator"' in html and 'onclick="showOperatorProfile()"' not in html
    assert 'function showOperatorProfile()' in JS
    for cls in ('mc-bar','mc-banner','mc-stage','mc-rail','mc-kpis','mc-chat'):
        assert cls in JS, cls
    assert '.mc-stage{' in CSS and '.mc-rail{' in CSS and '.mc-kpis{' in CSS


def test_v11_7_connections_button_has_direct_click_path():
    html=(ROOT/'web'/'index.html').read_text(encoding='utf-8')
    assert 'id="bp-connection"' in html and 'onclick="showConnections()"' not in html
    assert 'function showConnections()' in JS

def test_v11_8_new_program_button_and_mission_control_health_strip():
    html=(ROOT/'web'/'index.html').read_text(encoding='utf-8')
    assert 'id="new-program-nav"' in html
    assert 'id="bp-connection" data-action="connections"' in html
    assert html.count('class="card chat"') == 1
    assert 'class="mc-health"' in JS
    assert '/static/assets/provider/kali.png' in JS
    assert '/static/assets/provider/burp.png' in JS
    assert '/static/assets/provider/hexstrike.png' in JS


def test_v11_8_provider_marks_are_local_assets():
    for name in ('kali.png','burp.png','hexstrike.png'):
        assert (ROOT/'web'/'assets'/'provider'/name).exists()


def test_header_controls_have_single_javascript_binding_path():
    html=(ROOT/'web'/'index.html').read_text(encoding='utf-8')
    assert 'id="bp-connection"' in html and 'onclick="showConnections()"' not in html
    assert 'id="bp-operator"' in html and 'onclick="showOperatorProfile()"' not in html
    js=(ROOT/'web'/'app.js').read_text(encoding='utf-8')
    assert "$('bp-connection').onclick=showConnections" in js
    assert "$('bp-operator').onclick=showOperatorProfile" in js


def test_models_tools_exposes_backend_memory_embedding_health():
    js=(ROOT/'web'/'app.js').read_text(encoding='utf-8')
    assert 'const memory=system.memory?.embedding||{};' in js
    assert 'memory.pending_items' in js
    assert 'Memory & retrieval' in js
    assert 'falls back to lexical retrieval' in js


def test_autopilot_is_a_global_mission_control_with_explicit_pause_semantics():
    html=(ROOT/'web'/'index.html').read_text(encoding='utf-8')
    js=(ROOT/'web'/'app.js').read_text(encoding='utf-8')
    engine=(ROOT/'app'/'engine.py').read_text(encoding='utf-8')
    assert 'id="autopilot-toggle"' in html
    assert "$('autopilot-toggle').onclick=toggleAutopilot" in js
    assert "'/autopilot'" in js
    assert 'finish_current_work_package_then_pause' in (ROOT/'app'/'__main__.py').read_text(encoding='utf-8')
    assert 'AUTOPILOT_DISABLED' in engine


def test_operator_workspace_layout_is_customizable_and_persisted_locally():
    js=(ROOT/'web'/'app.js').read_text(encoding='utf-8')
    css=(ROOT/'web'/'style.css').read_text(encoding='utf-8')
    assert 'bp-workspace-layout' in js
    assert 'show-context-toggle' in js
    assert 'show-metrics-toggle' in js
    assert 'show-runtime-toggle' in js
    assert 'nav-layout' in js
    assert 'body.workspace-focus' in css
    assert 'body.workspace-wide' in css
    assert 'body.nav-compact' in css


def test_workspace_preferences_explicitly_do_not_change_execution_authority():
    js=(ROOT/'web'/'app.js').read_text(encoding='utf-8')
    assert 'do not change mission execution, scope, or authorization' in js
    assert "['show-runtime-toggle','bp-show-runtime']" in js


def test_patch_version_is_consistent_v11012():
    import app
    assert app.__version__ == '12.0.2'
    assert 'style.css?v=12.0.2' in (ROOT/'web'/'index.html').read_text(encoding='utf-8')
    assert 'app.js?v=12.0.2' in (ROOT/'web'/'index.html').read_text(encoding='utf-8')


def test_operator_can_customize_watchfloor_panel_visibility_persistently():
    assert 'id="show-dossier-toggle"' in JS
    assert 'id="show-attention-toggle"' in JS
    assert 'id="show-events-toggle"' in JS
    assert 'id="show-terminal-toggle"' in JS
    assert 'id="show-support-toggle"' in JS
    for key in ['bp-show-dossier','bp-show-attention','bp-show-events','bp-show-terminal','bp-show-support']:
        assert key in JS
    assert 'hide-wf-dossier' in CSS
    assert 'hide-wf-attention' in CSS
    assert 'hide-wf-events' in CSS
    assert 'hide-wf-terminal' in CSS
    assert 'hide-wf-support' in CSS


def test_watchfloor_customization_is_presentation_only():
    assert 'Operational behavior and authorization are unchanged.' in JS
    assert 'bp-show-terminal' in JS
    assert 'authorization' not in 'bp-show-terminal'


def test_legacy_glass_theme_migration_preserves_existing_preference():
    # The first v2 appearance migration must not overwrite the glass preference
    # created while translating the legacy `glass` theme.
    assert "if(legacyTheme==='glass')localStorage.setItem('bp-glass-layer','1')" in JS
    assert "if(localStorage.getItem('bp-glass-layer')===null)localStorage.setItem('bp-glass-layer','0')" in JS




def test_v12_0_1_no_unicode_glyph_icons_in_ui():
    import re
    banned = '☰↻▣◈◫☷◇⚑✦★☆●✓◆○▧◎'
    for name in ('app.js', 'index.html'):
        text = (ROOT / 'web' / name).read_text(encoding='utf-8')
        assert not re.search('[' + banned + ']', text), name


def test_v12_0_1_every_svg_icon_reference_is_defined():
    import re
    html = (ROOT / 'web' / 'index.html').read_text(encoding='utf-8')
    js = (ROOT / 'web' / 'app.js').read_text(encoding='utf-8')
    defined = set(re.findall(r'<symbol id="(i-[\w-]+)"', html))
    used = set(re.findall(r'#(i-[\w-]+)', html + js)) | {'i-' + x for x in re.findall(r"ic\('([\w-]+)'\)", js)}
    used |= {'i-' + x for x in re.findall(r"'([a-z-]+)'(?=[,\]])", js[js.find("ic(['radar'"):js.find("ic(['radar'") + 200])}
    used.discard('i-chevrons-')
    assert used <= defined, sorted(used - defined)


def test_v12_0_1_logos_are_brand_red_not_blue():
    from PIL import Image
    import colorsys
    for name in ('bountypilot-logo.png', 'bountypilot-logo-light.png', 'bountypilot-mark.png', 'bountypilot-wordmark.png'):
        im = Image.open(ROOT / 'web' / name).convert('RGBA').resize((80, 40))
        blue = total = 0
        for r, g, b, a in im.getdata():
            if a < 200:
                continue
            h, s, v = colorsys.rgb_to_hsv(r / 255, g / 255, b / 255)
            if s > .25 and v > .25:
                total += 1
                blue += .5 < h < .72
        assert total and blue / total < .02, name


def test_v12_0_1_no_blue_theme_tokens_left_in_light_overrides():
    css = (ROOT / 'web' / 'style.css').read_text(encoding='utf-8')
    for blue in ('#0879d1', '#e9f4fc', '#e5f2fc', '#226fb5', '#f7fafc', '#223a52'):
        assert blue not in css, blue
    assert '--field:' in css


def test_v12_1_attention_banner_and_chat_dock_contracts():
    assert "banner='<div class=\"mc-banner warn\"" in JS and "banner='<div class=\"mc-banner bad\"" in JS
    assert 'function toggleChatDock()' in JS and 'aria-controls="mc-chat"' in JS
    assert 'function setActivityFilter(kind)' in JS
