import os
import json
import logging
import struct
import zlib
from io import BytesIO
from pathlib import Path
from tempfile import gettempdir
from uuid import uuid4
from zipfile import ZipFile

TEST_DATABASE_PATH = Path(gettempdir()) / f"pcip-test-{uuid4().hex}.db"
TEST_DATABASE_PATH.unlink(missing_ok=True)
os.environ['DATABASE_URL'] = f"sqlite:///{TEST_DATABASE_PATH}"

import re
from glob import glob
import pytest
from types import SimpleNamespace
from contextlib import contextmanager
from fastapi.testclient import TestClient
from app.main import app
from datetime import datetime, timedelta, timezone
from sqlalchemy import func, select

from app.config import settings
from app.db import SessionLocal
from app.models import Organisation, User
from app.observability import configure_observability
from app.main import (
    InMemoryRateLimiter,
    activity_window,
    entra_identity_from_claims,
    now,
    rate_limiter,
)
from app.config import validate_runtime_settings

client = TestClient(app)


def test_research_workspace_reads_participant_api_answer_payloads():
    from app.research_workspace import response_body

    assert response_body('{"answer":"  Full app diary entry  ","choices":[]}') == 'Full app diary entry'


def test_passage_anchor_verification_uses_unicode_code_point_offsets_and_fails_closed():
    from app.passage_coding import text_anchor, verified_passage

    response = "Before 😀after"
    anchor = text_anchor(response, 7, 8)
    assert verified_passage(response, anchor) == "😀"
    assert verified_passage(response, anchor.replace("fingerprint", "wrong_fingerprint")) is None
    assert verified_passage(response, "not json") is None


def test_annotation_body_validation_preserves_content_without_accepting_blank_or_oversize_text():
    from app.annotations import MAX_ANNOTATION_LENGTH, normalise_annotation_body

    assert normalise_annotation_body("  Interpretive note  ") == "Interpretive note"
    with pytest.raises(ValueError, match="required"):
        normalise_annotation_body("   ")
    with pytest.raises(ValueError, match="characters or fewer"):
        normalise_annotation_body("x" * (MAX_ANNOTATION_LENGTH + 1))


def test_researcher_codebook_create_reparent_archive_and_restore():
    from app.models import ResearchCode
    with client:
        client.cookies.clear(); auth()
        studies = client.get('/studies')
        study_id = int(studies.text.split('/studies/')[1].split('"')[0])
        created = post_with_csrf(f'/studies/{study_id}/codebook', data={'name': 'Institutional trust', 'definition': 'Confidence in institutions', 'parent_code_id': ''}, follow_redirects=False)
        assert created.status_code == 303
        with SessionLocal() as db:
            parent = db.scalar(select(ResearchCode).where(ResearchCode.study_id == study_id, ResearchCode.name == 'Institutional trust'))
            assert parent is not None
        assert post_with_csrf(f'/studies/{study_id}/codebook', data={'name': 'Trust in officers', 'definition': '', 'parent_code_id': str(parent.id)}, follow_redirects=False).status_code == 303
        with SessionLocal() as db:
            child = db.scalar(select(ResearchCode).where(ResearchCode.study_id == study_id, ResearchCode.name == 'Trust in officers'))
            assert child is not None and child.parent_code_id == parent.id
        assert post_with_csrf(f'/studies/{study_id}/codebook/{child.id}/edit', data={'name': 'Trust in officers', 'definition': 'Revised', 'parent_code_id': ''}, follow_redirects=False).status_code == 303
        assert post_with_csrf(f'/studies/{study_id}/codebook/{child.id}/archive', follow_redirects=False).status_code == 303
        assert post_with_csrf(f'/studies/{study_id}/codebook/{child.id}/restore', follow_redirects=False).status_code == 303
        page = client.get(f'/studies/{study_id}/codebook')
        assert page.status_code == 200 and 'Institutional trust' in page.text and 'Trust in officers' in page.text


@pytest.fixture(scope='session', autouse=True)
def cleanup_test_database():
    yield
    from app.db import engine

    engine.dispose()
    TEST_DATABASE_PATH.unlink(missing_ok=True)


def csrf_token() -> str:
    page = client.get('/login')
    match = re.search(r'name="csrf_token" value="([^"]+)"', page.text)
    assert match is not None
    return match.group(1)


def post_with_csrf(path, data=None, files=None, follow_redirects=False):
    payload = dict(data or {})
    payload['csrf_token'] = csrf_token()
    return client.post(path, data=payload, files=files, follow_redirects=follow_redirects)


def unique_value(prefix: str) -> str:
    return f"{prefix}-{uuid4().hex[:8]}"


def login():
    return post_with_csrf('/login', data={'email': 'admin@politis.local', 'password': 'PolitisDemo!'}, follow_redirects=False)


def login_as(email: str, password: str):
    response = post_with_csrf('/login', data={'email': email, 'password': password}, follow_redirects=False)
    client.cookies.update(response.cookies)
    return response


def auth():
    r = login(); client.cookies.update(r.cookies); return r


def test_health_and_version():
    with client:
        data = client.get('/health').json()
        assert data['status'] == 'ok'
        assert data['version'] == '0.6.0'


def test_research_assistant_page_is_scoped_escaped_audited_and_fails_closed():
    from app.models import AuditEvent, Project, Study, User

    with client:
        client.cookies.clear()
        auth()
        with SessionLocal() as db:
            project_row = db.scalar(select(Project).order_by(Project.id))
            study_row = db.scalar(
                select(Study).where(Study.project_id == project_row.id).order_by(Study.id)
            )
            assert study_row is not None
        page = client.get(f'/projects/{project_row.id}/workspace/ask-ai')
        assert page.status_code == 200
        assert 'Ask AI' in page.text
        assert 'Select an authorised study' in page.text
        assert 'No chat history, embedding index, or AI answer is stored' in page.text

        question = '<script>alert("tenant")</script> Find relevant material'
        result = post_with_csrf(
            f'/projects/{project_row.id}/workspace/ask-ai',
            data={
                'study_id': str(study_row.id),
                'question': question,
                'task': 'retrieval',
                'include_researcher_analysis': 'true',
            },
        )
        assert result.status_code == 200
        assert '<script>alert("tenant")</script>' not in result.text
        assert '&lt;script&gt;' in result.text
        assert 'Assistant did not run' in result.text
        with SessionLocal() as db:
            event = db.scalar(
                select(AuditEvent)
                .where(AuditEvent.action == 'research_assistant.queried')
                .order_by(AuditEvent.id.desc())
            )
            assert event is not None
            assert question not in event.detail
            assert 'source_count' in event.detail
        history = client.get(f'/projects/{project_row.id}/workspace/audit')
        assert history.status_code == 200
        assert 'Research Assistant · Queried' in history.text
        assert question not in history.text

        with SessionLocal() as db:
            creator = db.scalar(select(User).where(User.email == 'admin@politis.local'))
            other_project = Project(
                organisation_id=creator.organisation_id,
                title=unique_value('Other project'),
                code=unique_value('OTHER'),
                created_by_id=creator.id,
            )
            db.add(other_project)
            db.flush()
            other_study = Study(
                organisation_id=creator.organisation_id,
                project_id=other_project.id,
                title='Outside selected project',
                code=unique_value('OUTSIDE'),
                created_by_id=creator.id,
            )
            db.add(other_study)
            db.commit()
            other_study_id = other_study.id
        forged = client.get(
            f'/projects/{project_row.id}/workspace/ask-ai?study_id={other_study_id}'
        )
        assert forged.status_code == 404
        with SessionLocal() as db:
            other_study = db.get(Study, other_study_id)
            other_project = db.get(Project, other_study.project_id)
            db.delete(other_study)
            db.flush()
            db.delete(other_project)
            db.commit()


def test_checkbox_control_rows_cannot_inherit_full_width_field_input_layout():
    """Protect checkbox/radio geometry, not merely input/label association."""
    css = Path('app/static/app.css').read_text()
    field_input_rule = css[
        css.index('.field input:not([type="checkbox"]):not([type="radio"])'):
        css.index('}', css.index('.field input:not([type="checkbox"]):not([type="radio"])'))
    ]
    control_row_rule = css[
        css.index('.control-row,'):
        css.index('}', css.index('.control-row,'))
    ]
    control_input_rule = css[
        css.index('.control-row input[type="checkbox"],'):
        css.index('}', css.index('.control-row input[type="checkbox"],'))
    ]
    assert 'width: 100%;' in field_input_rule
    assert 'grid-template-columns: var(--control-row-input) minmax(0, 1fr);' in control_row_rule
    assert 'inline-size: 1.1rem;' in control_input_rule
    assert 'min-inline-size: 1.1rem;' in control_input_rule

    for template_name in (
        'study_detail.html',
        'first_project_wizard.html',
        'join_study.html',
        'participant_portal.html',
    ):
        template = Path('app/templates', template_name).read_text()
        assert 'class="control-row"><input type="checkbox"' in template


def test_ai_suggestion_review_conversion_and_provenance_are_explicit_and_scoped():
    from app.models import Activity, ActivityResponse, AuditEvent, Participant, ResearchAnalysisSuggestion, ResearchFinding, Study, StudyMethodologyConfiguration

    with client:
        client.cookies.clear()
        auth()
        with SessionLocal() as db:
            administrator = db.scalar(select(User).where(User.email == "admin@politis.local"))
            study = db.scalar(select(Study).where(Study.organisation_id == administrator.organisation_id))
            assert study is not None
            configuration = db.scalar(select(StudyMethodologyConfiguration).where(StudyMethodologyConfiguration.study_id == study.id))
            if configuration is None:
                configuration = StudyMethodologyConfiguration(organisation_id=administrator.organisation_id, study_id=study.id)
                db.add(configuration)
            configuration.ai_enabled = True
            participant = Participant(organisation_id=administrator.organisation_id, reference=unique_value("AI-P"), name="AI provenance participant", created_by_id=administrator.id)
            activity = Activity(organisation_id=administrator.organisation_id, study_id=study.id, title="AI provenance source")
            db.add_all([participant, activity])
            db.flush()
            response = ActivityResponse(organisation_id=administrator.organisation_id, study_id=study.id, activity_id=activity.id, participant_id=participant.id, value_json='{"text":"A bounded participant account"}', status="submitted")
            db.add(response)
            db.flush()
            suggestion = ResearchAnalysisSuggestion(
                organisation_id=administrator.organisation_id,
                study_id=study.id,
                source_response_id=response.id,
                source_snapshot="A bounded source snapshot",
                suggested_codes_json='["access"]',
                provisional_insight="<script>alert(1)</script> Candidate access pattern",
                model_provider="approved-provider-record",
                model_deployment="model-v1",
                human_review_required=True,
            )
            db.add(suggestion)
            db.commit()
            administrator_id = administrator.id
            suggestion_id = suggestion.id
            response_id = response.id
            project_id = study.project_id

        analysis = client.get(f"/projects/{project_id}/workspace/analysis")
        assert analysis.status_code == 200
        assert "Suggestion creation is unavailable" in analysis.text
        assert "No approved provider-backed AI job is configured" in analysis.text
        assert "approved-provider-record" in analysis.text and "model-v1" in analysis.text
        assert "&lt;script&gt;alert(1)&lt;/script&gt; Candidate access pattern" in analysis.text
        assert "<script>alert(1)</script>" not in analysis.text

        accepted = post_with_csrf(
            f"/studies/{study.id}/research-analysis/{suggestion_id}/review",
            data={"decision": "accepted", "note": "Researcher will rewrite and verify"},
            follow_redirects=False,
        )
        assert accepted.status_code == 303
        converted = post_with_csrf(
            f"/studies/{study.id}/research-analysis/{suggestion_id}/convert-finding",
            data={"title": "Researcher verified access finding", "body": "Researcher-written interpretation after reviewing the source."},
            follow_redirects=False,
        )
        assert converted.status_code == 303
        with SessionLocal() as db:
            finding = db.scalar(select(ResearchFinding).where(ResearchFinding.originating_suggestion_id == suggestion_id))
            suggestion = db.get(ResearchAnalysisSuggestion, suggestion_id)
            assert finding is not None
            assert finding.created_by_id == administrator_id
            assert suggestion.status == "converted"
            assert db.scalar(select(AuditEvent).where(AuditEvent.action == "research_analysis.converted", AuditEvent.entity_id == str(suggestion_id))) is not None
            assert db.scalar(select(AuditEvent).where(AuditEvent.action == "research_finding.created_from_ai_suggestion", AuditEvent.entity_id == str(finding.id))) is not None
            finding_id = finding.id
            organisation_id = finding.organisation_id
            original_study_id = finding.study_id
        findings_page = client.get(f"/studies/{study.id}/findings")
        assert "Converted by a researcher from AI-generated suggestion" in findings_page.text
        assert "approved-provider-record" in findings_page.text
        assert post_with_csrf(
            f"/studies/{study.id}/research-analysis/{suggestion_id}/convert-finding",
            data={"title": "Duplicate conversion", "body": "This must not create a second finding."},
            follow_redirects=False,
        ).status_code == 409

        from app.privacy_lifecycle import _delete_research_derivatives
        with SessionLocal() as db:
            _delete_research_derivatives(
                db,
                organisation_id=organisation_id,
                study_id=original_study_id,
                response_ids={response_id},
            )
            db.commit()
            assert db.get(ResearchFinding, finding_id) is None
            assert db.get(ResearchAnalysisSuggestion, suggestion_id) is None
        assert finding_id

def test_readiness_checks_database():
    import app.main as main_module

    with client:
        data = client.get('/health/ready')
        assert data.status_code == 200
        assert data.json()['status'] == 'ready'
        assert data.json()['revision'] == main_module.APPLICATION_REVISION


def test_readiness_reports_the_non_sensitive_baked_image_revision(monkeypatch):
    import app.main as main_module

    expected_revision = 'a' * 40
    monkeypatch.setattr(main_module, 'APPLICATION_REVISION', expected_revision)
    with client:
        response = client.get('/health/ready')

    assert response.status_code == 200
    assert response.json()['revision'] == expected_revision


def test_readiness_fails_without_exposing_database_error(monkeypatch):
    import app.main as main_module

    class UnavailableEngine:
        def connect(self):
            raise RuntimeError('sensitive database connection detail')

    with client:
        monkeypatch.setattr(main_module, 'engine', UnavailableEngine())
        response = client.get('/health/ready')
    assert response.status_code == 503
    assert response.json() == {'status': 'unavailable'}
    assert 'sensitive' not in response.text


def test_observability_is_disabled_without_connection_string():
    candidate = SimpleNamespace(
        applicationinsights_connection_string=None,
    )
    assert configure_observability(candidate) is False


def test_login_and_dashboard():
    with client:
        r = auth(); assert r.status_code == 303
        d = client.get('/')
        assert d.status_code == 200 and 'Seven-day town centre diary' in d.text


def test_study_detail_route_requires_a_numeric_id_and_study_links_use_ids():
    with client:
        invalid = client.get('/studies/evidence-explorer', follow_redirects=False)
        assert invalid.status_code == 404
        auth()
        studies = client.get('/studies')
        assert studies.status_code == 200
        assert '/studies/1' in studies.text


def test_login_uses_transparent_citizen_centric_wordmark():
    with client:
        page = client.get('/login')
        assert page.status_code == 200
        assert 'src="/static/citizen-centric-logo.png"' in page.text
        assert 'alt="Citizen Centric by Politis"' in page.text
        assert 'politis_horizontal_master.png' not in page.text

    wordmark = Path('app/static/citizen-centric-logo.png')
    assert wordmark.exists()
    png = wordmark.read_bytes()
    assert png.startswith(b'\x89PNG\r\n\x1a\n')
    assert png[25] == 6  # PNG RGBA colour type.

    public_templates = [
        '_public_footer.html',
        'accept.html',
        'error.html',
        'forgot_password.html',
        'join_study.html',
        'login.html',
        'participant_portal.html',
        'public_home.html',
        'reset_password.html',
    ]
    for template_name in public_templates:
        template = Path('app/templates', template_name).read_text()
        if template_name == '_public_footer.html':
            assert '/static/citizen-centric-footer-wordmark-v2.png' in template
            assert 'alt="Citizen Centric by Politis"' in template
            assert '/static/citizen-centric-logo.png' not in template
        else:
            assert '/static/citizen-centric-logo.png' in template
            assert 'alt="Citizen Centric by Politis"' in template

    dockerfile = Path('Dockerfile').read_text()
    assert 'mobile/participant-app/assets/citizen-centric-logo.png' not in dockerfile


def test_public_footer_uses_a_visible_high_contrast_wordmark_without_a_png_mask():
    css = Path('app/static/app.css').read_text()
    footer = Path('app/templates/_public_footer.html').read_text()
    footer_asset = Path('app/static/citizen-centric-footer-wordmark-v2.png')

    assert 'citizen-centric-footer-wordmark-v2.png' in footer
    assert 'footer-wordmark-image' in footer
    assert 'width="900" height="204"' in footer
    assert 'brand-logo--wordmark' not in footer
    assert 'footer-wordmark"' not in footer
    assert '.public-nav a,\n.public-footer a' not in css
    assert '.public-footer-brand p {\n  max-width: 390px;\n  margin: 22px 0 0;\n  color: #e5efff;' in css
    assert '.public-footer-group h2 {\n  margin: 0 0 6px;\n  color: #fff;' in css
    assert '.public-footer-bottom small {\n  color: #e5efff;' in css
    assert css.index('.public-footer a {') > css.index('.public-footer {')
    assert '.public-footer .footer-wordmark-image {' in css
    footer_css = css[css.index('.public-footer .footer-wordmark-image {'):css.index('.text-link {')]
    assert 'filter:' not in footer_css
    assert '-webkit-mask:' not in css
    assert 'mask:' not in css
    assert footer_asset.exists()
    png = footer_asset.read_bytes()
    assert png.startswith(b'\x89PNG\r\n\x1a\n')
    assert png[25] == 6  # PNG RGBA colour type.

    # The dedicated footer asset must retain transparent corners rather than
    # shipping a white rectangular background into the blue footer.
    cursor = 8
    chunks = {}
    idat = []
    while cursor < len(png):
        length = struct.unpack('>I', png[cursor:cursor + 4])[0]
        name = png[cursor + 4:cursor + 8]
        data = png[cursor + 8:cursor + 8 + length]
        chunks[name] = data
        if name == b'IDAT':
            idat.append(data)
        cursor += length + 12
    width, height, bit_depth, color_type = struct.unpack('>IIBB', chunks[b'IHDR'][:10])
    assert (width, height, bit_depth, color_type) == (900, 204, 8, 6)
    decoded = zlib.decompress(b''.join(idat))
    assert decoded[0] == 0  # Asset uses unfiltered RGBA rows for stable inspection.
    assert decoded[4] == 0  # Top-left pixel alpha is transparent.
    last_row = (1 + width * 4) * (height - 1)
    assert decoded[last_row] == 0
    assert decoded[last_row + width * 4] == 0  # Bottom-right alpha is transparent.


def test_all_public_pages_render_the_shared_dedicated_footer_wordmark():
    public_paths = [
        '/', '/join-study', '/privacy', '/legal', '/support', '/contact',
        '/data-rights', '/consent', '/cookies', '/terms', '/accessibility',
        '/acceptable-use',
    ]
    with client:
        client.cookies.clear()
        for path in public_paths:
            page = client.get(path)
            assert page.status_code == 200, path
            assert 'src="/static/citizen-centric-footer-wordmark-v2.png"' in page.text, path


def test_public_homepage_is_available_without_authentication_and_keeps_workspace_data_private():
    with client:
        client.cookies.clear()
        homepage = client.get('/', follow_redirects=False)
        assert homepage.status_code == 200
        assert 'Civic intelligence for Place councils' in homepage.text
        assert 'Rigorous community research for better local decisions.' in homepage.text
        assert 'follow experience over time and turn participant evidence into accountable insight.' in homepage.text
        assert 'Administrative data often shows what happened.' in homepage.text
        assert 'Qualitative research helps explain why.' in homepage.text
        assert 'trained community ethnographers' in homepage.text
        assert 'Use stronger evidence in two directions.' in homepage.text
        assert 'Consultee responses, planning representations and planning enforcement concerns' in homepage.text
        assert 'Evidence submitted to principal authorities, government and regulators' in homepage.text
        assert 'It does not guarantee that the decision will change.' in homepage.text
        assert 'evidence-led co-design' in homepage.text.lower()
        assert 'seldom-heard perspectives' in homepage.text
        assert 'not statistical representation' in homepage.text
        assert 'Research enquiry' in homepage.text
        assert 'Why have reports about this planning issue fallen even though residents say the problem continues?' in homepage.text
        assert 'Participant account' in homepage.text
        evidence_excerpt = (
            '"We were told that the more reports the council received, the more likely it was that something would be done. '
            'My neighbours and I reported the same problems almost every day for months, but nothing changed. Eventually we '
            "stopped reporting them. The issue was still there, but it no longer felt worth the effort because we didn't "
            'believe another report would make any difference."'
        )
        assert evidence_excerpt in homepage.text
        assert 'Research codes' in homepage.text
        assert 'Codes support analysis. Researchers develop findings through comparison, context and interpretation' in homepage.text
        assert 'Provisional interpretation' in homepage.text
        assert 'Repeated reporting without visible action appears to reduce confidence in the reporting process' in homepage.text
        assert 'Provisional interpretation. Test against additional participant accounts and other evidence before treating it as a finding.' in homepage.text
        for code in [
            '#Trust',
            '#Disengagement',
            '#ReportingBehaviour',
            '#PerceivedImpact',
            '#PlanningEnforcement',
        ]:
            assert code in homepage.text
        assert 'href="/login">Researcher sign in</a>' in homepage.text
        assert 'NHS' not in homepage.text
        assert 'Universities' not in homepage.text
        assert 'Charities' not in homepage.text
        assert 'local councils' not in homepage.text.lower()
        assert 'town and parish councils' not in homepage.text.lower()
        assert 'href="#how-it-works">See how the platform works</a>' in homepage.text
        for legal_path in [
            '/privacy', '/cookies', '/terms', '/accessibility', '/acceptable-use',
            '/legal', '/contact', '/support',
        ]:
            assert f'href="{legal_path}"' in homepage.text
        assert 'footer-placeholder' not in homepage.text
        assert 'Politis Ltd · Company No. 13661766 · ICO ZB738312' in homepage.text
        assert 'Today’s activity' not in homepage.text
        assert 'daily activities' not in homepage.text.lower()
        assert 'Seven-day town centre diary' not in homepage.text
        assert 'Politis Demo Council' not in homepage.text
        assert 'name="description"' in homepage.text
        assert 'class="public-site"' in homepage.text
        assert 'Build understanding' in homepage.text
        assert 'Design the research' in homepage.text
        assert 'Develop evidence over time' in homepage.text
        assert 'Inform decisions and keep learning' in homepage.text
        assert 'Research is iterative.' in homepage.text

        login_page = client.get('/login')
        assert login_page.status_code == 200
        assert 'href="/">← Citizen Centric home</a>' in login_page.text
        assert 'href="/privacy"' in login_page.text

        protected = client.get('/projects', follow_redirects=False)
        assert protected.status_code == 303
        assert protected.headers['location'] == '/login'


def test_public_legal_publication_uses_only_source_complete_policy_text():
    from app.legal_content import public_legal_document

    for legal_slug in ('privacy', 'data-rights', 'accessibility', 'consent'):
        source_document = public_legal_document(legal_slug)
        assert source_document is not None
        assert source_document.is_published is True
        assert source_document.source_file.startswith('app/legal_sources/canonical/')
        rendered_text = ' '.join(
            paragraph
            for section in source_document.sections
            for paragraph in section.paragraphs
        )
        assert 'CLIENT INPUT REQUIRED' not in rendered_text
        assert '[confirm' not in rendered_text.lower()

    with client:
        client.cookies.clear()
        legal_centre = client.get('/legal')
        assert legal_centre.status_code == 200
        assert 'Legal Centre' in legal_centre.text
        for path, title in {
            '/privacy': 'Platform Privacy Notice',
            '/data-rights': 'Data Rights Policy',
            '/accessibility': 'Accessibility Policy',
            '/consent': 'Consent Notice',
        }.items():
            response = client.get(path)
            assert response.status_code == 200
            assert title in response.text
            assert 'Version 1.1' in response.text
            assert 'Effective 18 August 2026' in response.text
            assert 'aria-label="Contents"' in response.text
            assert 'CLIENT INPUT REQUIRED' not in response.text


def test_cookie_register_is_production_specific_and_placeholder_free():
    source = Path('app/legal_sources/canonical/cookie_policy_v1.md').read_text(
        encoding='utf-8'
    )
    for marker in (
        '[confirm',
        'confirm implementation',
        'classify by actual purpose',
        '[confirm diagnostics]',
    ):
        assert marker not in source.lower()

    with client:
        client.cookies.clear()
        response = client.get('/cookies')
        assert response.status_code == 200
        for technology in (
            'csrf_session',
            'public_auth_session',
            'flutter_secure_storage',
            'shared_preferences',
            'Azure Application Insights and Log Analytics',
        ):
            assert technology in response.text
        assert 'Google Analytics' in response.text
        assert 'Meta/Facebook Pixel' in response.text


def test_customer_agreements_are_owner_admin_only_and_source_backed():
    with client:
        client.cookies.clear()
        assert client.get('/agreements', follow_redirects=False).status_code == 303

        owner_login = login()
        client.cookies.update(owner_login.cookies)
        agreements = client.get('/agreements')
        assert agreements.status_code == 200
        assert 'Data Processing Agreement' in agreements.text

        document = client.get('/agreements/dpa')
        assert document.status_code == 200
        assert 'UK GDPR Article 28 Schedule to the Citizen Centric Organisation SaaS Terms' in document.text


def test_legal_inventory_and_public_routes_are_source_backed_and_placeholder_free():
    inventory = json.loads(Path('docs/participant_legal_document_inventory_v1_1.json').read_text(encoding='utf-8'))
    assert inventory['legal_pack'] == {
        'version': '1.1',
        'effective_date': '2026-08-18',
        'operator': 'Politis Ltd',
    }
    by_id = {item['id']: item for item in inventory['documents']}
    assert set(by_id) == {'privacy', 'data-rights', 'accessibility', 'consent'}

    public_routes = {
        'privacy': 'This is the platform-level privacy notice.',
        'data-rights': 'This policy explains how individuals may exercise rights',
        'accessibility': 'This policy applies to the Citizen Centric participant mobile application',
        'consent': 'This notice applies to people invited to take part in research',
    }
    placeholder_markers = ('CLIENT INPUT REQUIRED', '[confirm', 'example.com', 'TODO', 'TBC', 'Clause draft', 'Optional additions', '[Insert Date]', '[1.0]', 'Greys, Essex')
    with client:
        client.cookies.clear()
        for document_id, required_source_text in public_routes.items():
            item = by_id[document_id]
            source = Path(item['implementation'])
            text = source.read_text(encoding='utf-8')
            assert text.startswith(f'<!-- Canonical source: {item["source_filename"]} -->')
            assert required_source_text in text

            response = client.get(item['public_route'])
            assert response.status_code == 200
            assert required_source_text in response.text
            for marker in placeholder_markers:
                assert marker.lower() not in response.text.lower()


def test_global_user_can_hold_memberships_in_multiple_organisations():
    from app.models import Organisation, OrganisationMembership
    from app.security import decode_session, hash_password

    email = f"{unique_value('global-user')}@example.org"
    password = 'SecurePass123!'
    with client:
        client.cookies.clear()
        with SessionLocal() as db:
            existing_org = db.scalar(
                select(Organisation).order_by(Organisation.id)
            )
            second_org = Organisation(
                name=unique_value('Second organisation'),
                slug=unique_value('second-org').lower(),
            )
            db.add(second_org)
            db.flush()
            user = User(
                organisation_id=existing_org.id,
                name='Global User',
                email=email,
                password_hash=hash_password(password),
                role='researcher',
            )
            db.add(user)
            db.flush()
            db.add_all([
                OrganisationMembership(
                    user_id=user.id,
                    organisation_id=existing_org.id,
                    role='researcher',
                ),
                OrganisationMembership(
                    user_id=user.id,
                    organisation_id=second_org.id,
                    role='observer',
                ),
            ])
            db.commit()
            second_org_id = second_org.id
        response = login_as(email, password)
        assert response.status_code == 303
        assert response.headers['location'] == '/'
        assert client.cookies.get('session')
        switched = post_with_csrf(
            '/organisations/switch',
            data={'organisation_id': second_org_id},
            follow_redirects=False,
        )
        assert switched.status_code == 303
        identity = decode_session(client.cookies.get('session'))
        assert identity is not None
        assert identity.organisation_id == second_org_id
        dashboard = client.get('/')
        assert dashboard.status_code == 200
        assert 'Observer' in dashboard.text


def test_platform_admin_is_explicit_and_customer_owner_cannot_open_global_view():
    from app.models import Organisation

    with client:
        client.cookies.clear()
        auth()
        denied = client.get('/admin', follow_redirects=False)
        assert denied.status_code == 404

        with SessionLocal() as db:
            owner = db.scalar(select(User).where(User.email == 'admin@politis.local'))
            assert owner is not None
            owner.is_platform_admin = True
            db.add(Organisation(name=unique_value('Customer organisation'), slug=unique_value('customer-org').lower()))
            db.commit()

        client.cookies.clear()
        auth()
        allowed = client.get('/admin')
        assert allowed.status_code == 200
        assert 'Platform administration' in allowed.text
        assert 'Customer organisations' in allowed.text


def set_local_platform_admin(enabled: bool = True) -> tuple[int, int]:
    """Set only the seeded local test identity's platform flag."""
    with SessionLocal() as db:
        user = db.scalar(select(User).where(User.email == 'admin@politis.local'))
        assert user is not None
        user.is_platform_admin = enabled
        db.commit()
        return user.id, user.organisation_id


def create_customer_organisation_through_ui(name: str, slug: str):
    set_local_platform_admin()
    client.cookies.clear()
    auth()
    return post_with_csrf(
        '/admin/organisations',
        data={'name': name, 'slug': slug},
        follow_redirects=False,
    )


def create_lifecycle_organisation(prefix: str = 'Lifecycle customer') -> tuple[int, str]:
    name = unique_value(prefix)
    slug = unique_value(prefix.lower().replace(' ', '-')).lower()
    response = create_customer_organisation_through_ui(name, slug)
    assert response.status_code == 303
    with SessionLocal() as db:
        organisation = db.scalar(select(Organisation).where(Organisation.slug == slug))
        assert organisation is not None
        return organisation.id, organisation.name


def test_platform_admin_customer_organisation_form_and_post_are_server_protected():
    from app.models import OrganisationMembership
    from app.security import hash_password

    restricted_accounts = []
    with client:
        set_local_platform_admin()
        client.cookies.clear()
        auth()
        dashboard = client.get('/admin')
        form = client.get('/admin/organisations/new')
        assert dashboard.status_code == 200
        assert 'href="/admin/organisations/new"' in dashboard.text
        assert form.status_code == 200
        assert 'action="/admin/organisations"' in form.text
        assert 'name="csrf_token"' in form.text
        assert 'name="name"' in form.text
        assert 'name="slug"' in form.text

        set_local_platform_admin(False)
        client.cookies.clear()
        auth()
        assert client.get('/admin/organisations/new').status_code == 404
        denied_owner_post = post_with_csrf(
            '/admin/organisations',
            data={'name': unique_value('Denied owner'), 'slug': unique_value('denied-owner')},
            follow_redirects=False,
        )
        assert denied_owner_post.status_code == 404

        with SessionLocal() as db:
            organisation = db.scalar(select(Organisation).where(Organisation.slug == 'politis-demo'))
            assert organisation is not None
            for role in ('admin', 'researcher', 'observer'):
                email = f"{unique_value(role)}@example.org"
                password = 'RoleBoundaryPass123!'
                user = User(
                    organisation_id=organisation.id,
                    name=f'{role.title()} boundary user',
                    email=email,
                    password_hash=hash_password(password),
                    role=role,
                    is_platform_admin=False,
                )
                db.add(user)
                db.flush()
                db.add(OrganisationMembership(
                    user_id=user.id,
                    organisation_id=organisation.id,
                    role=role,
                ))
                restricted_accounts.append((email, password))
            db.commit()

        for email, password in restricted_accounts:
            client.cookies.clear()
            assert login_as(email, password).status_code == 303
            assert client.get('/admin/organisations/new').status_code == 404
            denied = post_with_csrf(
                '/admin/organisations',
                data={'name': unique_value('Denied role'), 'slug': unique_value('denied-role')},
                follow_redirects=False,
            )
            assert denied.status_code == 404

        client.cookies.clear()
        unauthenticated_token = csrf_token()
        unauthenticated = client.post(
            '/admin/organisations',
            data={
                'name': unique_value('Denied anonymous'),
                'slug': unique_value('denied-anonymous'),
                'csrf_token': unauthenticated_token,
            },
            follow_redirects=False,
        )
        assert unauthenticated.status_code == 303
        assert unauthenticated.headers['location'] == '/login'


def test_platform_admin_creates_isolated_customer_organisation_atomically():
    from app.models import AuditEvent, OrganisationMembership, Project
    from app.security import decode_session

    name = unique_value('Dunstable Town Council')
    slug = unique_value('dunstable-town-council')
    with client:
        creator_id, original_organisation_id = set_local_platform_admin()
        with SessionLocal() as db:
            creator = db.get(User, creator_id)
            assert creator is not None
            original_memberships = {
                (membership.organisation_id, membership.role, membership.is_active)
                for membership in creator.memberships
            }
            all_memberships_before = db.scalar(select(func.count(OrganisationMembership.id)))
            unrelated_memberships_before = db.scalar(
                select(func.count(OrganisationMembership.id)).where(
                    OrganisationMembership.user_id != creator_id
                )
            )

        client.cookies.clear()
        auth()
        response = post_with_csrf(
            '/admin/organisations',
            data={'name': f'  {name}  ', 'slug': f'  {slug}  '},
            follow_redirects=False,
        )
        assert response.status_code == 303
        assert response.headers['location'] == '/admin'
        session_identity = decode_session(client.cookies.get('session'))
        assert session_identity is not None
        assert session_identity.organisation_id == original_organisation_id

        with SessionLocal() as db:
            organisation = db.scalar(select(Organisation).where(Organisation.slug == slug))
            assert organisation is not None
            assert organisation.name == name
            assert organisation.archived_at is None
            assert db.scalar(
                select(func.count(Organisation.id)).where(Organisation.slug == slug)
            ) == 1
            membership = db.scalar(select(OrganisationMembership).where(
                OrganisationMembership.user_id == creator_id,
                OrganisationMembership.organisation_id == organisation.id,
            ))
            assert membership is not None
            assert membership.role == 'owner'
            assert membership.is_active is True
            creator = db.get(User, creator_id)
            assert creator is not None
            assert creator.is_platform_admin is True
            assert original_memberships.issubset({
                (row.organisation_id, row.role, row.is_active)
                for row in creator.memberships
            })
            assert db.scalar(select(func.count(OrganisationMembership.id))) == all_memberships_before + 1
            assert db.scalar(
                select(func.count(OrganisationMembership.id)).where(
                    OrganisationMembership.user_id != creator_id
                )
            ) == unrelated_memberships_before
            event = db.scalar(select(AuditEvent).where(
                AuditEvent.action == 'platform_admin.organisation_created',
                AuditEvent.entity_type == 'organisation',
                AuditEvent.entity_id == str(organisation.id),
            ))
            assert event is not None
            assert event.actor_user_id == creator_id
            assert event.organisation_id == organisation.id
            assert event.detail == ''
            new_organisation_id = organisation.id
            assert db.scalar(select(func.count(Project.id)).where(
                Project.organisation_id == new_organisation_id
            )) == 0

        refreshed_dashboard = client.get('/admin')
        assert refreshed_dashboard.status_code == 200
        assert 'Customer organisation created.' in refreshed_dashboard.text
        assert name in refreshed_dashboard.text
        switcher_page = client.get('/')
        assert f'<option value="{new_organisation_id}"' in switcher_page.text
        assert name in switcher_page.text

        switched = post_with_csrf(
            '/organisations/switch',
            data={'organisation_id': new_organisation_id},
            follow_redirects=False,
        )
        assert switched.status_code == 303
        empty_projects = client.get('/projects')
        assert empty_projects.status_code == 200
        assert 'No projects have been created.' in empty_projects.text
        assert 'Town Centre Experience' not in empty_projects.text


def test_customer_organisation_accepts_an_explicit_valid_edited_slug():
    name = unique_value('Bedfordshire Research Partnership')
    edited_slug = unique_value('beds-research')
    with client:
        response = create_customer_organisation_through_ui(name, edited_slug)
        assert response.status_code == 303
        with SessionLocal() as db:
            organisation = db.scalar(select(Organisation).where(Organisation.name == name))
            assert organisation is not None
            assert organisation.slug == edited_slug


@pytest.mark.parametrize(
    ('name', 'slug', 'expected_message'),
    [
        ('', 'valid-slug', 'Enter an organisation name.'),
        ('Valid organisation', '', 'Enter an organisation slug.'),
        ('Valid organisation', 'Invalid Slug', 'Use lowercase letters and numbers'),
        ('Valid organisation', '-leading-hyphen', 'Use lowercase letters and numbers'),
        ('Valid organisation', 'double--hyphen', 'Use lowercase letters and numbers'),
        ('x' * 201, 'valid-slug', 'Organisation names must be 200 characters or fewer.'),
        ('Valid organisation', 'x' * 101, 'Organisation slugs must be 100 characters or fewer.'),
    ],
)
def test_customer_organisation_validation_rejects_invalid_boundaries(name, slug, expected_message):
    with client:
        set_local_platform_admin()
        with SessionLocal() as db:
            organisations_before = db.scalar(select(func.count(Organisation.id)))
        response = create_customer_organisation_through_ui(name, slug)
        assert response.status_code == 400
        assert expected_message in response.text
        with SessionLocal() as db:
            assert db.scalar(select(func.count(Organisation.id))) == organisations_before


def test_customer_organisation_duplicate_name_slug_and_submission_fail_closed():
    first_name = unique_value('Duplicate customer')
    first_slug = unique_value('duplicate-customer')
    with client:
        first = create_customer_organisation_through_ui(first_name, first_slug)
        assert first.status_code == 303

        duplicate_name = create_customer_organisation_through_ui(
            first_name,
            unique_value('different-slug'),
        )
        assert duplicate_name.status_code == 409
        assert 'An organisation with this name already exists.' in duplicate_name.text

        duplicate_slug = create_customer_organisation_through_ui(
            unique_value('Different name'),
            first_slug,
        )
        assert duplicate_slug.status_code == 409
        assert 'An organisation with this slug already exists.' in duplicate_slug.text

        duplicate_submit = create_customer_organisation_through_ui(first_name, first_slug)
        assert duplicate_submit.status_code == 409
        with SessionLocal() as db:
            assert db.scalar(select(func.count(Organisation.id)).where(
                Organisation.name == first_name,
                Organisation.slug == first_slug,
            )) == 1


def test_customer_organisation_creation_is_post_only_and_csrf_protected():
    name = unique_value('Request safety council')
    slug = unique_value('request-safety-council')
    with client:
        set_local_platform_admin()
        client.cookies.clear()
        auth()
        method_not_allowed = client.get('/admin/organisations', follow_redirects=False)
        assert method_not_allowed.status_code == 405
        missing_csrf = client.post(
            '/admin/organisations',
            data={'name': name, 'slug': slug},
            follow_redirects=False,
        )
        assert missing_csrf.status_code == 422
        invalid_csrf = client.post(
            '/admin/organisations',
            data={'name': name, 'slug': slug, 'csrf_token': 'not-the-session-token'},
            follow_redirects=False,
        )
        assert invalid_csrf.status_code == 403
        with SessionLocal() as db:
            assert db.scalar(select(Organisation.id).where(Organisation.slug == slug)) is None


def test_customer_organisation_membership_failure_rolls_back_everything(monkeypatch):
    import app.main as main_module
    from app.models import AuditEvent, OrganisationMembership

    name = unique_value('Atomic rollback council')
    slug = unique_value('atomic-rollback-council')

    def fail_membership(*_args, **_kwargs):
        raise RuntimeError('simulated membership failure')

    with client:
        creator_id, _ = set_local_platform_admin()
        with SessionLocal() as db:
            memberships_before = db.scalar(select(func.count(OrganisationMembership.id)))
            creation_audits_before = db.scalar(select(func.count(AuditEvent.id)).where(
                AuditEvent.action == 'platform_admin.organisation_created',
                AuditEvent.actor_user_id == creator_id,
            ))
        client.cookies.clear()
        auth()
        monkeypatch.setattr(main_module, 'add_organisation_membership', fail_membership)
        with pytest.raises(RuntimeError, match='simulated membership failure'):
            post_with_csrf(
                '/admin/organisations',
                data={'name': name, 'slug': slug},
                follow_redirects=False,
            )

    with SessionLocal() as db:
        assert db.scalar(select(Organisation.id).where(Organisation.slug == slug)) is None
        assert db.scalar(select(func.count(OrganisationMembership.id))) == memberships_before
        assert db.scalar(select(func.count(AuditEvent.id)).where(
            AuditEvent.action == 'platform_admin.organisation_created',
            AuditEvent.actor_user_id == creator_id,
        )) == creation_audits_before


def test_new_customer_organisation_remains_hidden_from_unrelated_owner():
    from app.models import OrganisationMembership
    from app.security import hash_password

    name = unique_value('Private customer workspace')
    slug = unique_value('private-customer-workspace')
    unrelated_name = unique_value('Unrelated owner council')
    unrelated_slug = unique_value('unrelated-owner-council')
    unrelated_email = f"{unique_value('unrelated-owner')}@example.org"
    password = 'UnrelatedOwnerPass123!'

    with client:
        assert create_customer_organisation_through_ui(name, slug).status_code == 303
        with SessionLocal() as db:
            new_organisation = db.scalar(select(Organisation).where(Organisation.slug == slug))
            assert new_organisation is not None
            unrelated_organisation = Organisation(name=unrelated_name, slug=unrelated_slug)
            db.add(unrelated_organisation)
            db.flush()
            unrelated_owner = User(
                organisation_id=unrelated_organisation.id,
                name='Unrelated owner',
                email=unrelated_email,
                password_hash=hash_password(password),
                role='owner',
                is_platform_admin=False,
            )
            db.add(unrelated_owner)
            db.flush()
            db.add(OrganisationMembership(
                user_id=unrelated_owner.id,
                organisation_id=unrelated_organisation.id,
                role='owner',
            ))
            db.commit()
            new_organisation_id = new_organisation.id

        client.cookies.clear()
        assert login_as(unrelated_email, password).status_code == 303
        home = client.get('/')
        assert home.status_code == 200
        assert name not in home.text
        assert '/admin/organisations/new' not in home.text
        assert client.get('/admin').status_code == 404
        assert client.get('/admin/organisations/new').status_code == 404
        switch_attempt = post_with_csrf(
            '/organisations/switch',
            data={'organisation_id': new_organisation_id},
            follow_redirects=False,
        )
        assert switch_attempt.status_code == 403
        projects = client.get('/projects')
        assert projects.status_code == 200
        assert name not in projects.text
        assert 'Town Centre Experience' not in projects.text


def test_organisation_deletion_policy_classifies_every_scoped_model():
    from app.db import Base
    from app.models import AuditEvent, OrganisationMembership
    from app.organisation_lifecycle import MEANINGFUL_ORGANISATION_MODELS

    scoped_models = {
        mapper.class_
        for mapper in Base.registry.mappers
        if 'organisation_id' in mapper.local_table.c
    }
    classified_models = {
        model for model, _label in MEANINGFUL_ORGANISATION_MODELS
    } | {AuditEvent, OrganisationMembership}

    assert scoped_models == classified_models


def test_platform_admin_lifecycle_routes_are_server_protected():
    organisation_id, organisation_name = create_lifecycle_organisation('Protected lifecycle')
    active_organisation_id, _ = create_lifecycle_organisation('Protected active lifecycle')
    with client:
        _, platform_home_id = set_local_platform_admin()
        client.cookies.clear()
        auth()
        assert client.get(
            f'/admin/organisations/{platform_home_id}/archive'
        ).status_code == 409
        dashboard = client.get('/admin')
        assert 'Platform operations home' in dashboard.text
        archived = post_with_csrf(
            f'/admin/organisations/{organisation_id}/archive',
            follow_redirects=False,
        )
        assert archived.status_code == 303

        set_local_platform_admin(False)
        client.cookies.clear()
        auth()
        assert post_with_csrf(
            f'/admin/organisations/{active_organisation_id}/archive',
            follow_redirects=False,
        ).status_code == 404
        assert client.get(f'/admin/organisations/{organisation_id}/delete').status_code == 404
        assert post_with_csrf(
            f'/admin/organisations/{organisation_id}/restore',
            follow_redirects=False,
        ).status_code == 404
        assert post_with_csrf(
            f'/admin/organisations/{organisation_id}/delete',
            data={'confirmation': organisation_name},
            follow_redirects=False,
        ).status_code == 404

        client.cookies.clear()
        assert client.get(
            f'/admin/organisations/{organisation_id}/delete',
            follow_redirects=False,
        ).status_code == 303
        assert client.post(
            f'/admin/organisations/{organisation_id}/restore',
            data={'csrf_token': 'not-authorised'},
            follow_redirects=False,
        ).status_code == 303
        assert client.post(
            f'/admin/organisations/{active_organisation_id}/archive',
            data={'csrf_token': 'not-authorised'},
            follow_redirects=False,
        ).status_code == 303


def test_archive_restore_preserve_research_data_and_control_normal_access():
    from app.models import (
        Activity,
        ActivityResponse,
        AuditEvent,
        EvidenceFile,
        OrganisationMembership,
        Participant,
        ParticipantInvitation,
        ParticipantMessage,
        Project,
        Study,
        StudyConsentDocument,
        StudyEnrolment,
    )
    from app.security import token_hash

    organisation_id, organisation_name = create_lifecycle_organisation('Retained research')
    with SessionLocal() as db:
        administrator = db.scalar(select(User).where(User.email == 'admin@politis.local'))
        assert administrator is not None
        project = Project(
            organisation_id=organisation_id,
            title='Retained project',
            code=unique_value('RETAINED-PROJECT').upper(),
            created_by_id=administrator.id,
        )
        db.add(project)
        db.flush()
        study_row = Study(
            organisation_id=organisation_id,
            project_id=project.id,
            title='Retained study',
            code=unique_value('RETAINED-STUDY').upper(),
            created_by_id=administrator.id,
        )
        participant_row = Participant(
            organisation_id=organisation_id,
            reference=unique_value('RETAINED-PARTICIPANT').upper(),
            name='Retained participant',
            consent_status='granted',
            created_by_id=administrator.id,
        )
        db.add_all([study_row, participant_row])
        db.flush()
        activity = Activity(
            organisation_id=organisation_id,
            study_id=study_row.id,
            title='Retained activity',
        )
        db.add(activity)
        db.flush()
        response_row = ActivityResponse(
            organisation_id=organisation_id,
            study_id=study_row.id,
            activity_id=activity.id,
            participant_id=participant_row.id,
            value_json='{"answer":"retained"}',
            status='submitted',
        )
        invitation = ParticipantInvitation(
            organisation_id=organisation_id,
            participant_id=participant_row.id,
            study_id=study_row.id,
            token_hash=token_hash(unique_value('retained-invitation')),
            expires_at=now() + timedelta(days=7),
            accepted_at=now(),
            invited_by_id=administrator.id,
        )
        consent_document = StudyConsentDocument(
            organisation_id=organisation_id,
            study_id=study_row.id,
            document_type='consent_text',
            title='Retained consent',
            version='1.0',
            reference='retained-consent',
            effective_date='2026-09-04',
            body='Retained historical consent content.',
            content_sha256='a' * 64,
        )
        db.add_all([
            response_row,
            invitation,
            consent_document,
            StudyEnrolment(
                organisation_id=organisation_id,
                study_id=study_row.id,
                participant_id=participant_row.id,
            ),
            ParticipantMessage(
                organisation_id=organisation_id,
                study_id=study_row.id,
                participant_id=participant_row.id,
                sender_type='participant',
                body='Retained message',
            ),
        ])
        db.flush()
        evidence = EvidenceFile(
            organisation_id=organisation_id,
            study_id=study_row.id,
            activity_id=activity.id,
            participant_id=participant_row.id,
            response_id=response_row.id,
            original_name='retained.txt',
            stored_name=unique_value('retained-evidence.txt'),
            content_type='text/plain',
        )
        db.add(evidence)
        db.add(AuditEvent(
            organisation_id=organisation_id,
            actor_user_id=administrator.id,
            action='research.retained_event',
            entity_type='study',
            entity_id=str(study_row.id),
        ))
        db.commit()
        membership_count = db.scalar(
            select(func.count(OrganisationMembership.id)).where(
                OrganisationMembership.organisation_id == organisation_id
            )
        )
        record_ids = {
            Project: project.id,
            Study: study_row.id,
            Participant: participant_row.id,
            Activity: activity.id,
            ActivityResponse: response_row.id,
            EvidenceFile: evidence.id,
            ParticipantInvitation: invitation.id,
            StudyConsentDocument: consent_document.id,
        }

    with client:
        set_local_platform_admin()
        client.cookies.clear()
        auth()
        confirmation = client.get(f'/admin/organisations/{organisation_id}/archive')
        assert confirmation.status_code == 200
        assert 'data and memberships are retained unchanged' in confirmation.text
        archived = post_with_csrf(
            f'/admin/organisations/{organisation_id}/archive',
            follow_redirects=False,
        )
        assert archived.status_code == 303

        active_list = client.get('/admin?organisation_status=active')
        archived_list = client.get('/admin?organisation_status=archived')
        assert organisation_name not in active_list.text
        assert organisation_name in archived_list.text
        assert 'organisation-row--archived' in archived_list.text
        assert 'Review permanent deletion' in archived_list.text
        assert organisation_name not in client.get('/').text
        assert post_with_csrf(
            '/organisations/switch',
            data={'organisation_id': organisation_id},
            follow_redirects=False,
        ).status_code == 403

        deletion_review = client.get(f'/admin/organisations/{organisation_id}/delete')
        assert deletion_review.status_code == 200
        assert 'Permanent deletion unavailable.' in deletion_review.text
        for expected_reason in (
            '1 projects',
            '1 studies',
            '1 participants',
            '1 study consent documents',
            '1 activities',
            '1 submissions or responses',
            '1 messages',
            '1 evidence files',
            '1 audit records',
        ):
            assert expected_reason in deletion_review.text

        restored = post_with_csrf(
            f'/admin/organisations/{organisation_id}/restore',
            follow_redirects=False,
        )
        assert restored.status_code == 303
        assert organisation_name in client.get('/admin?organisation_status=active').text
        assert post_with_csrf(
            '/organisations/switch',
            data={'organisation_id': organisation_id},
            follow_redirects=False,
        ).status_code == 303

    with SessionLocal() as db:
        organisation = db.get(Organisation, organisation_id)
        assert organisation is not None and organisation.archived_at is None
        for model, record_id in record_ids.items():
            assert db.get(model, record_id) is not None
        assert db.scalar(
            select(func.count(OrganisationMembership.id)).where(
                OrganisationMembership.organisation_id == organisation_id
            )
        ) == membership_count
        actions = set(db.scalars(select(AuditEvent.action).where(
            AuditEvent.organisation_id == organisation_id
        )).all())
        assert 'platform_admin.organisation_archived' in actions
        assert 'platform_admin.organisation_restored' in actions


def test_archived_stale_session_cannot_read_or_mutate_organisation():
    from app.models import OrganisationMembership, Project
    from app.security import encode_session, hash_password

    organisation_id, _ = create_lifecycle_organisation('Stale session')
    email = f"{unique_value('stale-session')}@example.org"
    password = 'StaleSessionPass123!'
    with SessionLocal() as db:
        user = User(
            organisation_id=organisation_id,
            name='Stale session owner',
            email=email,
            password_hash=hash_password(password),
            role='owner',
        )
        db.add(user)
        db.flush()
        db.add(OrganisationMembership(
            user_id=user.id,
            organisation_id=organisation_id,
            role='owner',
        ))
        db.commit()
        user_id = user.id
        session_version = user.session_version

    with client:
        set_local_platform_admin()
        client.cookies.clear()
        auth()
        assert post_with_csrf(
            f'/admin/organisations/{organisation_id}/archive',
            follow_redirects=False,
        ).status_code == 303

        client.cookies.clear()
        client.cookies.set('session', encode_session(user_id, session_version, organisation_id))
        assert client.get('/projects', follow_redirects=False).status_code == 303
        projects_before = None
        with SessionLocal() as db:
            projects_before = db.scalar(select(func.count(Project.id)).where(
                Project.organisation_id == organisation_id
            ))
        denied_write = post_with_csrf(
            '/projects',
            data={
                'title': 'Must not be created',
                'code': unique_value('STALE-DENIED').upper(),
            },
            follow_redirects=False,
        )
        assert denied_write.status_code == 303
        with SessionLocal() as db:
            assert db.scalar(select(func.count(Project.id)).where(
                Project.organisation_id == organisation_id
            )) == projects_before

        client.cookies.clear()
        refused_login = login_as(email, password)
        assert refused_login.status_code == 200
        assert 'does not currently have access to an active organisation' in refused_login.text


def test_archiving_selected_customer_organisation_rescopes_platform_admin_session():
    from app.security import decode_session

    organisation_id, _ = create_lifecycle_organisation('Selected archive')
    with client:
        administrator_id, original_organisation_id = set_local_platform_admin()
        client.cookies.clear()
        auth()
        assert post_with_csrf(
            '/organisations/switch',
            data={'organisation_id': organisation_id},
            follow_redirects=False,
        ).status_code == 303
        selected = decode_session(client.cookies.get('session'))
        assert selected is not None and selected.organisation_id == organisation_id

        archived = post_with_csrf(
            f'/admin/organisations/{organisation_id}/archive',
            follow_redirects=False,
        )
        assert archived.status_code == 303
        rescoped = decode_session(client.cookies.get('session'))
        assert rescoped is not None
        assert rescoped.user_id == administrator_id
        assert rescoped.organisation_id == original_organisation_id
        assert client.get('/admin').status_code == 200


def test_archived_organisation_blocks_participant_sessions_and_invitation_entry():
    from app.models import (
        Participant,
        ParticipantInvitation,
        Project,
        PublicAuthSession,
        Study,
    )
    from app.security import token_hash

    organisation_id, _ = create_lifecycle_organisation('Archived participant scope')
    invitation_token = unique_value('archived-participant-invitation')
    api_token = unique_value('archived-participant-api-session')
    with SessionLocal() as db:
        administrator = db.scalar(select(User).where(User.email == 'admin@politis.local'))
        assert administrator is not None
        project = Project(
            organisation_id=organisation_id,
            title='Archived participant project',
            code=unique_value('ARCHIVED-PARTICIPANT-PROJECT').upper(),
            created_by_id=administrator.id,
        )
        db.add(project)
        db.flush()
        study_row = Study(
            organisation_id=organisation_id,
            project_id=project.id,
            title='Archived participant study',
            code=unique_value('ARCHIVED-PARTICIPANT-STUDY').upper(),
            created_by_id=administrator.id,
        )
        participant_row = Participant(
            organisation_id=organisation_id,
            reference=unique_value('ARCHIVED-PARTICIPANT').upper(),
            name='Archived participant',
            consent_status='granted',
            created_by_id=administrator.id,
        )
        db.add_all([study_row, participant_row])
        db.flush()
        invitation = ParticipantInvitation(
            organisation_id=organisation_id,
            participant_id=participant_row.id,
            study_id=study_row.id,
            token_hash=token_hash(invitation_token),
            expires_at=now() + timedelta(days=7),
            accepted_at=now(),
            invited_by_id=administrator.id,
        )
        db.add(invitation)
        db.flush()
        db.add(PublicAuthSession(
            scope='participant_api',
            session_hash=token_hash(api_token),
            participant_invitation_id=invitation.id,
            expires_at=now() + timedelta(hours=1),
        ))
        db.commit()

    with client:
        set_local_platform_admin()
        client.cookies.clear()
        auth()
        assert post_with_csrf(
            f'/admin/organisations/{organisation_id}/archive',
            follow_redirects=False,
        ).status_code == 303
        api_response = client.get(
            '/api/v1/participant/session',
            headers={'Authorization': f'Bearer {api_token}'},
        )
        assert api_response.status_code == 401
        invitation_page = client.get(f'/join-study?token={invitation_token}')
        assert invitation_page.status_code == 200
        assert 'This invitation has expired, been used or been revoked.' in invitation_page.text


def test_empty_archived_organisation_requires_fresh_safe_confirmed_delete():
    from app.models import AuditEvent, OrganisationMembership, Project

    organisation_id, organisation_name = create_lifecycle_organisation('Disposable empty')
    with SessionLocal() as db:
        unrelated_organisation_id = db.scalar(
            select(Organisation.id).where(Organisation.slug == 'politis-demo')
        )
        assert unrelated_organisation_id is not None
        unrelated_memberships_before = db.scalar(
            select(func.count(OrganisationMembership.id)).where(
                OrganisationMembership.organisation_id != organisation_id
            )
        )
        unrelated_projects_before = db.scalar(
            select(func.count(Project.id)).where(
                Project.organisation_id != organisation_id
            )
        )

    with client:
        set_local_platform_admin()
        client.cookies.clear()
        auth()
        assert client.post(
            f'/admin/organisations/{organisation_id}/archive',
            follow_redirects=False,
        ).status_code == 422
        assert client.post(
            f'/admin/organisations/{organisation_id}/restore',
            follow_redirects=False,
        ).status_code == 422
        active_delete = post_with_csrf(
            f'/admin/organisations/{organisation_id}/delete',
            data={'confirmation': organisation_name},
            follow_redirects=False,
        )
        assert active_delete.status_code == 409
        assert 'Archive this organisation' in active_delete.text

        assert post_with_csrf(
            f'/admin/organisations/{organisation_id}/archive',
            follow_redirects=False,
        ).status_code == 303
        assessment = client.get(f'/admin/organisations/{organisation_id}/delete')
        assert assessment.status_code == 200
        assert 'This archived organisation is empty.' in assessment.text
        assert 'Permanently delete organisation' in assessment.text
        assert client.get(
            f'/admin/organisations/{organisation_id}/delete',
            follow_redirects=False,
        ).status_code == 200
        with SessionLocal() as db:
            assert db.get(Organisation, organisation_id) is not None

        assert client.post(
            f'/admin/organisations/{organisation_id}/delete',
            data={'confirmation': organisation_name},
            follow_redirects=False,
        ).status_code == 422
        incorrect = post_with_csrf(
            f'/admin/organisations/{organisation_id}/delete',
            data={'confirmation': 'wrong organisation'},
            follow_redirects=False,
        )
        assert incorrect.status_code == 400
        assert 'Enter the organisation name exactly' in incorrect.text

        deleted = post_with_csrf(
            f'/admin/organisations/{organisation_id}/delete',
            data={'confirmation': organisation_name},
            follow_redirects=False,
        )
        assert deleted.status_code == 303

    with SessionLocal() as db:
        assert db.get(Organisation, organisation_id) is None
        assert db.scalar(select(OrganisationMembership.id).where(
            OrganisationMembership.organisation_id == organisation_id
        )) is None
        assert db.get(Organisation, unrelated_organisation_id) is not None
        assert db.scalar(
            select(func.count(OrganisationMembership.id)).where(
                OrganisationMembership.organisation_id != organisation_id
            )
        ) == unrelated_memberships_before
        assert db.scalar(
            select(func.count(Project.id)).where(
                Project.organisation_id != organisation_id
            )
        ) == unrelated_projects_before
        durable_audit = db.scalar(select(AuditEvent).where(
            AuditEvent.action == 'platform_admin.organisation_deleted',
            AuditEvent.entity_id == str(organisation_id),
        ))
        assert durable_audit is not None
        assert durable_audit.organisation_id == unrelated_organisation_id


def test_permanent_delete_rechecks_safety_after_confirmation_page():
    from app.models import Project

    organisation_id, organisation_name = create_lifecycle_organisation('Delete race')
    with client:
        set_local_platform_admin()
        client.cookies.clear()
        auth()
        assert post_with_csrf(
            f'/admin/organisations/{organisation_id}/archive',
            follow_redirects=False,
        ).status_code == 303
        assert 'This archived organisation is empty.' in client.get(
            f'/admin/organisations/{organisation_id}/delete'
        ).text

        with SessionLocal() as db:
            administrator = db.scalar(select(User).where(User.email == 'admin@politis.local'))
            assert administrator is not None
            project = Project(
                organisation_id=organisation_id,
                title='Appeared after assessment',
                code=unique_value('RACE-PROJECT').upper(),
                created_by_id=administrator.id,
            )
            db.add(project)
            db.commit()

        refused = post_with_csrf(
            f'/admin/organisations/{organisation_id}/delete',
            data={'confirmation': organisation_name},
            follow_redirects=False,
        )
        assert refused.status_code == 409
        assert '1 projects' in refused.text
    with SessionLocal() as db:
        assert db.get(Organisation, organisation_id) is not None
        assert db.scalar(select(Project.id).where(
            Project.organisation_id == organisation_id
        )) is not None


def test_permanent_delete_transaction_rolls_back_on_audit_failure(monkeypatch):
    import app.main as main_module
    from app.models import AuditEvent, OrganisationMembership

    organisation_id, organisation_name = create_lifecycle_organisation('Delete rollback')
    with client:
        set_local_platform_admin()
        client.cookies.clear()
        auth()
        assert post_with_csrf(
            f'/admin/organisations/{organisation_id}/archive',
            follow_redirects=False,
        ).status_code == 303

        original_audit = main_module.audit

        def fail_deletion_audit(*args, **kwargs):
            if args[3] == 'platform_admin.organisation_deleted':
                raise RuntimeError('simulated durable audit failure')
            return original_audit(*args, **kwargs)

        monkeypatch.setattr(main_module, 'audit', fail_deletion_audit)
        with pytest.raises(RuntimeError, match='simulated durable audit failure'):
            post_with_csrf(
                f'/admin/organisations/{organisation_id}/delete',
                data={'confirmation': organisation_name},
                follow_redirects=False,
            )

    with SessionLocal() as db:
        assert db.get(Organisation, organisation_id) is not None
        assert db.scalar(select(OrganisationMembership.id).where(
            OrganisationMembership.organisation_id == organisation_id
        )) is not None
        assert db.scalar(select(AuditEvent.id).where(
            AuditEvent.organisation_id == organisation_id,
            AuditEvent.action == 'platform_admin.organisation_archived',
        )) is not None


def test_customer_organisation_slug_suggestion_has_a_stable_editable_contract():
    javascript = Path('app/static/app.js').read_text()
    template = Path('app/templates/platform_organisation_create.html').read_text()

    assert 'function organisationSlugFromName(value)' in javascript
    assert '.normalize("NFKD")' in javascript
    assert '.replace(/[^a-z0-9]+/g, "-")' in javascript
    assert 'if (!slugWasEdited)' in javascript
    assert 'data-organisation-name' in template
    assert 'data-organisation-slug' in template
    assert 'pattern="[a-z0-9]+(?:-[a-z0-9]+)*"' in template


def test_rivermere_completion_endpoint_is_non_sensitive_and_platform_detail_is_restricted():
    from app.models import DemoImportStatus

    with client:
        client.cookies.clear()
        with SessionLocal() as db:
            db.merge(DemoImportStatus(
                dataset='rivermere', status='running', phase='owner_configuration_validated',
                content_version='1.1.0', error_category=None,
            ))
            db.commit()
        signal = client.get('/api/v1/rivermere/verification')
        assert signal.status_code == 200
        assert set(signal.json()) == {
            'dataset', 'content_version', 'verified', 'verified_at', 'import_status',
            'current_phase', 'error_category', 'started_at', 'committed_at',
        }
        assert signal.json()['dataset'] == 'rivermere'
        assert signal.json()['import_status'] == 'running'
        assert signal.json()['current_phase'] == 'owner_configuration_validated'
        assert '@' not in json.dumps(signal.json())

        auth()
        with SessionLocal() as db:
            user = db.scalar(select(User).where(User.email == 'admin@politis.local'))
            was_platform_admin = user.is_platform_admin
            user.is_platform_admin = False
            db.commit()
        denied = client.get('/api/v1/platform/rivermere/verification', follow_redirects=False)
        assert denied.status_code == 404
        with SessionLocal() as db:
            user = db.scalar(select(User).where(User.email == 'admin@politis.local'))
            user.is_platform_admin = was_platform_admin
            db.commit()


def test_customer_cannot_cross_tenant_study_or_participant_object_ids():
    from app.models import Organisation, OrganisationMembership, Participant, Project, Study
    from app.security import hash_password

    customer_email = f"{unique_value('customer-owner')}@example.org"
    customer_password = 'CustomerPass123!'
    with client:
        with SessionLocal() as db:
            other_org = Organisation(name=unique_value('Other council'), slug=unique_value('other-council').lower())
            db.add(other_org)
            db.flush()
            customer_org = Organisation(name=unique_value('Customer council'), slug=unique_value('customer-council').lower())
            db.add(customer_org)
            db.flush()
            customer = User(organisation_id=customer_org.id, name='Customer owner', email=customer_email, password_hash=hash_password(customer_password), role='owner')
            db.add(customer)
            db.flush()
            db.add(OrganisationMembership(user_id=customer.id, organisation_id=customer_org.id, role='owner'))
            project = Project(organisation_id=other_org.id, title='Other project', code=unique_value('OTHER-PROJECT').upper(), description='', status='draft', created_by_id=customer.id)
            db.add(project)
            db.flush()
            study_row = Study(organisation_id=other_org.id, project_id=project.id, title='Other study', code=unique_value('OTHER-STUDY').upper(), description='', methodology='diary', status='draft', created_by_id=customer.id)
            participant_row = Participant(organisation_id=other_org.id, reference=unique_value('OTHER-PARTICIPANT').upper(), name='Other participant', status='prospective', consent_status='pending', communication_preference='email', created_by_id=customer.id)
            db.add_all([study_row, participant_row])
            db.commit()
            other_study_id, other_participant_id = study_row.id, participant_row.id

        client.cookies.clear()
        assert login_as(customer_email, customer_password).status_code == 303
        assert client.get(f'/studies/{other_study_id}', follow_redirects=False).status_code == 404
        assert client.get(f'/participants/{other_participant_id}', follow_redirects=False).status_code == 404
        assert client.get('/admin', follow_redirects=False).status_code == 404


def test_entra_identity_requires_configured_tenant_claim():
    original_tenant = settings.entra_tenant_id
    try:
        settings.entra_tenant_id = 'expected-tenant'
        common = {
            'sub': 'entra-subject',
            'preferred_username': 'researcher@example.org',
            'name': 'Researcher',
        }
        assert entra_identity_from_claims(common) is None
        assert entra_identity_from_claims(
            {**common, 'tid': 'different-tenant'}
        ) is None
        assert entra_identity_from_claims(
            {**common, 'tid': 'expected-tenant'}
        ) == (
            'entra-subject',
            'researcher@example.org',
            'Researcher',
        )
    finally:
        settings.entra_tenant_id = original_tenant


def test_activity_window_uses_study_start_and_offsets():
    start = now()
    study = SimpleNamespace(start_at=start)
    activity = SimpleNamespace(
        release_offset_days=1,
        due_offset_days=3,
    )
    assert activity_window(
        study,
        activity,
        start + timedelta(hours=12),
    )['status'] == 'upcoming'
    assert activity_window(
        study,
        activity,
        start + timedelta(days=2),
    )['status'] == 'open'
    assert activity_window(
        study,
        activity,
        start + timedelta(days=4),
    )['status'] == 'closed'
    assert activity_window(
        SimpleNamespace(start_at=None),
        activity,
        start,
    )['status'] == 'open'


def test_project_and_study_creation():
    with client:
        auth()
        p = post_with_csrf('/projects', data={'title': 'Access Study', 'code': 'ACC-001', 'description': 'Test', 'status_value': 'live'}, follow_redirects=False)
        assert p.status_code == 303
        page = client.get('/projects'); assert 'Access Study' in page.text
        project_id = int(page.text.split('/projects/')[1].split('"')[0])
        s = post_with_csrf(f'/projects/{project_id}/studies', data={'title': 'Access diary', 'code': 'ACC-D01', 'description': 'Diary', 'methodology': 'diary', 'status_value': 'recruiting'}, follow_redirects=False)
        assert s.status_code == 303
        detail = client.get(s.headers['location'])
        assert 'Access diary' in detail.text


def test_study_governance_blocks_live_until_controller_decisions_are_recorded():
    with client:
        auth()
        project_code = unique_value('GOVP').upper()
        study_code = unique_value('GOVS').upper()
        project = post_with_csrf(
            '/projects',
            data={'title': 'Governance project', 'code': project_code, 'description': '', 'status_value': 'draft'},
            follow_redirects=False,
        )
        project_id = int(project.headers['location'].rsplit('/', 1)[-1])
        created = post_with_csrf(
            f'/projects/{project_id}/studies',
            data={'title': 'Governance study', 'code': study_code, 'description': '', 'methodology': 'diary', 'status_value': 'draft'},
            follow_redirects=False,
        )
        study_id = int(created.headers['location'].rsplit('/', 1)[-1])
        blocked = post_with_csrf(f'/studies/{study_id}/status', data={'status_value': 'live'}, follow_redirects=False)
        assert blocked.status_code == 400
        assert 'launch readiness' in blocked.text.lower()

        missing_references = _controller_governance_payload()
        for key in [
            'participant_information_reference', 'participant_information_version', 'participant_information_effective_date',
            'privacy_notice_reference', 'privacy_notice_version', 'privacy_notice_effective_date',
            'consent_text_reference', 'consent_text_version', 'consent_text_effective_date',
        ]:
            missing_references[key] = ''
        incomplete = post_with_csrf(
            f'/studies/{study_id}/governance', data=missing_references, follow_redirects=False,
        )
        assert incomplete.status_code == 303
        blocked_for_documents = post_with_csrf(
            f'/studies/{study_id}/status', data={'status_value': 'live'}, follow_redirects=False,
        )
        assert blocked_for_documents.status_code == 400
        assert 'participant information reference' in blocked_for_documents.text

        saved = post_with_csrf(
            f'/studies/{study_id}/governance',
            data={
                'controller_name': 'Test controller',
                'controller_privacy_contact': 'privacy@example.test',
                'sponsor_name': '',
                'research_contact': 'research@example.test',
                'participant_population': 'Synthetic pilot participants',
                'data_categories': 'Contact details and diary responses',
                'special_category_data': 'no',
                'article_6_lawful_basis': 'Controller-approved lawful basis',
                'article_9_condition': '',
                'participation_consent_configured': 'true',
                'participant_information_available': 'true',
                'privacy_information_available': 'true',
                'participant_information_reference': 'PI-GOV-1',
                'participant_information_version': '1.0',
                'participant_information_effective_date': '15 August 2026',
                'participant_information_body': 'Synthetic participant information for this governed study.',
                'privacy_notice_reference': 'PN-GOV-1',
                'privacy_notice_version': '1.0',
                'privacy_notice_effective_date': '15 August 2026',
                'privacy_notice_body': 'Synthetic study privacy notice for this governed study.',
                'consent_text_reference': 'CT-GOV-1',
                'consent_text_version': '1.0',
                'consent_text_effective_date': '15 August 2026',
                'consent_text_body': 'I consent to take part in this synthetic governed study.',
                    'retention_description': 'Controller-approved study retention schedule',
                    'deletion_retention_exception': 'None',
                'withdrawal_process_defined': 'true',
                'deletion_handling_defined': 'true',
                'features_assessed': 'true',
                'ai_features_disclosed': 'false',
                'international_transfer_assessment': 'recorded',
                'ethics_status': 'recorded',
                'dpia_status': 'not_required',
                'security_considerations': 'Access is limited to authorised study users.',
            },
            follow_redirects=False,
        )
        assert saved.status_code == 303
        detail = client.get(f'/studies/{study_id}')
        assert 'Study governance and launch readiness' in detail.text
        assert 'Complete' in detail.text
        methodology = post_with_csrf(
            f'/studies/{study_id}/methodology-configuration',
            data={
                'primary_methodology_id': 'M08',
                'methodology_variant': 'inductive',
                'research_questions': 'How do synthetic participants describe access?',
                'protocol_reference': 'METHOD-GOV-1',
                'protocol_version': '1.0',
                'sampling_approach': 'Information-rich purposive sampling',
                'data_collection_plan': 'Structured text diaries',
                'researcher_confirmation': 'true',
            },
            follow_redirects=False,
        )
        assert methodology.status_code == 303
        live = post_with_csrf(f'/studies/{study_id}/status', data={'status_value': 'live'}, follow_redirects=False)
        assert live.status_code == 303


def _controller_governance_payload(version: str = '1.0') -> dict[str, str]:
    return {
        'controller_name': 'Test controller',
        'controller_privacy_contact': 'privacy@example.test',
        'sponsor_name': '',
        'research_contact': 'research@example.test',
        'participant_population': 'Synthetic pilot participants',
        'data_categories': 'Contact details and diary responses',
        'special_category_data': 'no',
        'article_6_lawful_basis': 'Controller-approved lawful basis',
        'article_9_condition': '',
        'participation_consent_configured': 'true',
        'participant_information_available': 'true',
        'privacy_information_available': 'true',
        'participant_information_reference': f'PI-{version}',
        'participant_information_version': version,
        'participant_information_effective_date': '15 August 2026',
        'participant_information_body': f'Participant information for the synthetic study, version {version}.',
        'privacy_notice_reference': f'PN-{version}',
        'privacy_notice_version': version,
        'privacy_notice_effective_date': '15 August 2026',
        'privacy_notice_body': f'Study privacy notice for the synthetic study, version {version}.',
        'consent_text_reference': f'CT-{version}',
        'consent_text_version': version,
        'consent_text_effective_date': '15 August 2026',
        'consent_text_body': f'I consent to take part in the synthetic study, version {version}.',
        'retention_description': 'Controller-approved study retention schedule',
        'deletion_retention_exception': 'None',
        'withdrawal_process_defined': 'true',
        'deletion_handling_defined': 'true',
        'features_assessed': 'true',
        'ai_features_disclosed': 'false',
        'international_transfer_assessment': 'recorded',
        'ethics_status': 'recorded',
        'dpia_status': 'not_required',
        'security_considerations': 'Access is limited to authorised study users.',
    }


def _governance_write_counts() -> tuple[int, int, int, int, int]:
    from app.models import (
        AuditEvent,
        StudyConsentBundle,
        StudyConsentBundleDocument,
        StudyConsentDocument,
        StudyGovernance,
    )

    with SessionLocal() as db:
        return tuple(
            db.scalar(select(func.count(model.id)))
            for model in (
                StudyGovernance,
                StudyConsentDocument,
                StudyConsentBundle,
                StudyConsentBundleDocument,
                AuditEvent,
            )
        )


def test_governance_document_metadata_limits_are_validated_before_writes():
    from app.models import StudyGovernance

    with client:
        auth()
        project = post_with_csrf(
            '/projects',
            data={
                'title': 'Metadata validation project',
                'code': unique_value('MDVP').upper(),
                'description': '',
                'status_value': 'draft',
            },
            follow_redirects=False,
        )
        project_id = int(project.headers['location'].rsplit('/', 1)[-1])
        study = post_with_csrf(
            f'/projects/{project_id}/studies',
            data={
                'title': 'Metadata validation study',
                'code': unique_value('MDVS').upper(),
                'description': '',
                'methodology': 'diary',
                'status_value': 'draft',
            },
            follow_redirects=False,
        )
        study_id = int(study.headers['location'].rsplit('/', 1)[-1])

        valid = _controller_governance_payload()
        for prefix in ('participant_information', 'privacy_notice', 'consent_text'):
            valid[f'{prefix}_reference'] = 'r' * 500
            valid[f'{prefix}_version'] = 'v' * 80
            valid[f'{prefix}_effective_date'] = 'd' * 30

        before_first_rejection = _governance_write_counts()
        first_rejection = dict(valid)
        first_rejection['participant_information_effective_date'] = 'd' * 31
        rejected = post_with_csrf(
            f'/studies/{study_id}/governance', data=first_rejection, follow_redirects=False,
        )
        assert rejected.status_code == 400
        assert rejected.json()['detail'] == (
            'Participant information effective date must be 30 characters or fewer.'
        )
        assert _governance_write_counts() == before_first_rejection

        saved = post_with_csrf(
            f'/studies/{study_id}/governance', data=valid, follow_redirects=False,
        )
        assert saved.status_code == 303
        detail = client.get(saved.headers['location'])
        assert detail.status_code == 200
        for prefix in ('participant_information', 'privacy_notice', 'consent_text'):
            assert f'name="{prefix}_reference" maxlength="500"' in detail.text
            assert f'name="{prefix}_version" maxlength="80"' in detail.text
            assert f'name="{prefix}_effective_date" maxlength="30"' in detail.text

        with SessionLocal() as db:
            governance = db.scalar(select(StudyGovernance).where(StudyGovernance.study_id == study_id))
            assert governance is not None
            original_metadata = {
                field: getattr(governance, field)
                for field in (
                    'participant_information_reference',
                    'participant_information_version',
                    'participant_information_effective_date',
                )
            }

        for field, maximum, label in (
            ('participant_information_reference', 500, 'reference'),
            ('participant_information_version', 80, 'version'),
            ('participant_information_effective_date', 30, 'effective date'),
        ):
            before_update_rejection = _governance_write_counts()
            invalid_update = dict(valid)
            invalid_update[field] = 'x' * (maximum + 1)
            rejected = post_with_csrf(
                f'/studies/{study_id}/governance', data=invalid_update, follow_redirects=False,
            )
            assert rejected.status_code == 400
            assert f'Participant information {label} must be {maximum} characters or fewer.' in rejected.json()['detail']
            assert _governance_write_counts() == before_update_rejection
            with SessionLocal() as db:
                governance = db.scalar(select(StudyGovernance).where(StudyGovernance.study_id == study_id))
                assert governance is not None
                assert {
                    field: getattr(governance, field)
                    for field in original_metadata
                } == original_metadata


def test_participant_api_exposes_scoped_document_references_and_snapshots_consent_evidence():
    from app.models import OutboxEmail, ParticipantInvitation

    with client:
        auth()
        project = post_with_csrf('/projects', data={'title': 'Bound consent project', 'code': unique_value('BCP').upper(), 'description': '', 'status_value': 'draft'}, follow_redirects=False)
        project_id = int(project.headers['location'].rsplit('/', 1)[-1])
        created = post_with_csrf(f'/projects/{project_id}/studies', data={'title': 'Bound consent study', 'code': unique_value('BCS').upper(), 'description': '', 'methodology': 'diary', 'status_value': 'draft'}, follow_redirects=False)
        study_id = int(created.headers['location'].rsplit('/', 1)[-1])
        configured = post_with_csrf(
            f'/studies/{study_id}/governance',
            data=_controller_governance_payload(),
            follow_redirects=False,
        )
        assert configured.status_code == 303
    token, participant_id, _ = _create_participant_invitation_for_api('consent-documents', study_id=study_id)
    with client:
        landing = client.get(f'/join-study?token={token}', follow_redirects=False)
        assert landing.status_code == 303
        review = client.get('/join-study')
        assert review.status_code == 200
        assert 'Study-specific information and consent' in review.text
        assert 'Participant information for the synthetic study, version 1.0.' in review.text
        assert 'Legal Centre provides supplementary platform information' in review.text
        blocked = post_with_csrf('/join-study', data={'consent': 'true'}, follow_redirects=False)
        assert blocked.status_code == 400
        exchange = _exchange_participant_api_session(token)
        assert exchange.status_code == 200
        headers = {'Authorization': f"Bearer {exchange.json()['session']['access_token']}", 'Content-Type': 'application/json'}

        documents = client.get('/api/v1/participant/legal-documents?study_id=999999', headers=headers)
        assert documents.status_code == 200
        body = documents.json()
        assert body['study_id'] == study_id
        assert body['bundle_id']
        assert [(item['document_type'], item['version'], item['reference']) for item in body['documents']] == [
            ('participant_information', '1.0', 'PI-1.0'),
            ('privacy_notice', '1.0', 'PN-1.0'),
            ('consent_text', '1.0', 'CT-1.0'),
        ]
        assert body['documents'][0]['body'].startswith('Participant information')
        mismatch = client.post('/api/v1/participant/consent', json={'consent': True, 'document_hashes': {}}, headers=headers)
        assert mismatch.status_code == 409
        accepted = client.post('/api/v1/participant/consent', json={'consent': True, 'document_hashes': {item['document_type']: item['content_sha256'] for item in body['documents']}}, headers=headers)
        assert accepted.status_code == 200

        with SessionLocal() as db:
            invitation = db.scalar(select(ParticipantInvitation).where(ParticipantInvitation.participant_id == participant_id, ParticipantInvitation.study_id == study_id).order_by(ParticipantInvitation.id.desc()))
            assert invitation is not None
            assert invitation.participant_information_reference == 'PI-1.0'
            assert invitation.privacy_notice_version == '1.0'
            assert invitation.consent_text_effective_date == '15 August 2026'

        updated = post_with_csrf(
            f'/studies/{study_id}/governance',
            data=_controller_governance_payload('2.0'),
            follow_redirects=False,
        )
        assert updated.status_code == 303
        refreshed_documents = client.get('/api/v1/participant/legal-documents', headers=headers)
        assert refreshed_documents.json()['documents'][0]['version'] == '1.0'
        with SessionLocal() as db:
            invitation = db.scalar(select(ParticipantInvitation).where(ParticipantInvitation.participant_id == participant_id, ParticipantInvitation.study_id == study_id))
            assert invitation is not None
            assert invitation.participant_information_reference == 'PI-1.0'
            assert invitation.privacy_notice_version == '1.0'

        second_study = post_with_csrf(
            f'/projects/{project_id}/studies',
            data={'title': 'Independent consent study', 'code': unique_value('BCS2').upper(), 'description': '', 'methodology': 'diary', 'status_value': 'draft'},
            follow_redirects=False,
        )
        second_study_id = int(second_study.headers['location'].rsplit('/', 1)[-1])
        assert post_with_csrf(f'/studies/{second_study_id}/governance', data=_controller_governance_payload('2.0'), follow_redirects=False).status_code == 303
        assert post_with_csrf(f'/studies/{second_study_id}/enrol', data={'participant_id': participant_id}, follow_redirects=False).status_code == 303
        assert post_with_csrf(f'/studies/{second_study_id}/invite/{participant_id}', follow_redirects=False).status_code == 303
        with SessionLocal() as db:
            second_email = db.scalar(select(OutboxEmail).where(OutboxEmail.participant_id == participant_id, OutboxEmail.study_id == second_study_id).order_by(OutboxEmail.id.desc()))
            assert second_email is not None
            second_token = second_email.body.split('token=')[1].strip()
        second_exchange = _exchange_participant_api_session(second_token)
        assert second_exchange.status_code == 200
        assert second_exchange.json()['participant']['consent_status'] == 'granted'
        assert second_exchange.json()['next_action'] == 'consent_required'
        second_headers = {'Authorization': f"Bearer {second_exchange.json()['session']['access_token']}", 'Content-Type': 'application/json'}
        second_session = client.get('/api/v1/participant/session', headers=second_headers)
        assert second_session.json()['next_action'] == 'consent_required'
        assert second_session.json()['invitation']['study_id'] == second_study_id
        second_documents = client.get('/api/v1/participant/legal-documents', headers=second_headers).json()['documents']
        assert {document['version'] for document in second_documents} == {'2.0'}
        assert client.post('/api/v1/participant/consent', json={'consent': True, 'document_hashes': {item['document_type']: item['content_sha256'] for item in second_documents}}, headers=second_headers).status_code == 200

        available = client.get(
            '/api/v1/participant/session/available-studies',
            headers=headers,
            follow_redirects=False,
        )
        assert available.status_code == 200
        assert available.headers.get('cache-control') == 'no-store'
        assert {item['study_id'] for item in available.json()['data']} == {
            study_id,
            second_study_id,
        }

        denied = client.post(
            '/api/v1/participant/session/switch',
            json={'study_id': second_study_id + 999999},
            headers=headers,
            follow_redirects=False,
        )
        assert denied.status_code == 403

        switched = client.post(
            '/api/v1/participant/session/switch',
            json={'study_id': second_study_id},
            headers=headers,
            follow_redirects=False,
        )
        assert switched.status_code == 200
        assert switched.headers.get('cache-control') == 'no-store'
        switched_body = switched.json()
        assert switched_body['invitation']['study_id'] == second_study_id
        assert switched_body['next_action'] == 'portal'
        assert 'access_token' in switched_body['session']
        switched_headers = {
            'Authorization': f"Bearer {switched_body['session']['access_token']}",
        }
        switched_session = client.get('/api/v1/participant/session', headers=switched_headers)
        assert switched_session.status_code == 200
        assert switched_session.json()['study_scope'] == [second_study_id]
        assert client.get(
            f'/api/v1/participant/portal?study_id={study_id}',
            headers=switched_headers,
            follow_redirects=False,
        ).status_code == 403
        switched_back = client.post(
            '/api/v1/participant/session/switch',
            json={'study_id': study_id},
            headers=switched_headers,
            follow_redirects=False,
        )
        assert switched_back.status_code == 200
        assert switched_back.json()['invitation']['study_id'] == study_id
        switched_back_headers = {
            'Authorization': f"Bearer {switched_back.json()['session']['access_token']}",
        }
        switched_back_session = client.get(
            '/api/v1/participant/session',
            headers=switched_back_headers,
        )
        assert switched_back_session.status_code == 200
        assert switched_back_session.json()['study_scope'] == [study_id]
        assert client.get(
            f'/api/v1/participant/portal?study_id={second_study_id}',
            headers=switched_back_headers,
            follow_redirects=False,
        ).status_code == 403
        # Switching rotates the target study's old active session without
        # revealing its raw token or broadening either token's scope.
        assert client.get('/api/v1/participant/session', headers=second_headers).status_code == 401

        with SessionLocal() as db:
            first = db.scalar(select(ParticipantInvitation).where(ParticipantInvitation.participant_id == participant_id, ParticipantInvitation.study_id == study_id))
            second = db.scalar(select(ParticipantInvitation).where(ParticipantInvitation.participant_id == participant_id, ParticipantInvitation.study_id == second_study_id))
            assert first is not None and first.accepted_at is not None and first.consent_bundle_id
            assert second is not None and second.accepted_at is not None and second.consent_bundle_id
            assert first.consent_bundle_id != second.consent_bundle_id


def test_incomplete_governance_invalidates_current_bundle_without_changing_historical_invitations():
    from app.models import ParticipantInvitation, StudyGovernance

    with client:
        auth()
        project = post_with_csrf('/projects', data={'title': 'Bundle invalidation project', 'code': unique_value('BIP').upper(), 'description': '', 'status_value': 'draft'}, follow_redirects=False)
        project_id = int(project.headers['location'].rsplit('/', 1)[-1])
        created = post_with_csrf(f'/projects/{project_id}/studies', data={'title': 'Bundle invalidation study', 'code': unique_value('BIS').upper(), 'description': '', 'methodology': 'diary', 'status_value': 'draft'}, follow_redirects=False)
        study_id = int(created.headers['location'].rsplit('/', 1)[-1])
        assert post_with_csrf(f'/studies/{study_id}/governance', data=_controller_governance_payload('1.0'), follow_redirects=False).status_code == 303

    token, participant_id, _ = _create_participant_invitation_for_api('bundle-invalidation', study_id=study_id)
    with client:
        exchange = _exchange_participant_api_session(token)
        headers = {'Authorization': f"Bearer {exchange.json()['session']['access_token']}", 'Content-Type': 'application/json'}
        documents = client.get('/api/v1/participant/legal-documents', headers=headers).json()['documents']
        assert client.post('/api/v1/participant/consent', json={'consent': True, 'document_hashes': {item['document_type']: item['content_sha256'] for item in documents}}, headers=headers).status_code == 200
        with SessionLocal() as db:
            invitation_a = db.scalar(select(ParticipantInvitation).where(ParticipantInvitation.participant_id == participant_id, ParticipantInvitation.study_id == study_id))
            assert invitation_a is not None and invitation_a.consent_bundle_id
            bundle_v1 = invitation_a.consent_bundle_id

        incomplete = _controller_governance_payload('2.0')
        incomplete['privacy_notice_effective_date'] = ''
        assert post_with_csrf(f'/studies/{study_id}/governance', data=incomplete, follow_redirects=False).status_code == 303
        with SessionLocal() as db:
            governance = db.scalar(select(StudyGovernance).where(StudyGovernance.study_id == study_id))
            historical = db.scalar(select(ParticipantInvitation).where(ParticipantInvitation.participant_id == participant_id, ParticipantInvitation.study_id == study_id))
            assert governance is not None and governance.current_consent_bundle_id is None
            assert historical is not None and historical.consent_bundle_id == bundle_v1 and historical.accepted_at is not None

        blocked = post_with_csrf(f'/studies/{study_id}/invite/{participant_id}', follow_redirects=False)
        assert blocked.status_code == 400
        assert 'already has a live invitation for this study' in blocked.text.lower()

        assert post_with_csrf(f'/studies/{study_id}/governance', data=_controller_governance_payload('2.0'), follow_redirects=False).status_code == 303
        assert post_with_csrf(f'/participant-invitations/{invitation_a.id}/resend', follow_redirects=False).status_code == 303
        with SessionLocal() as db:
            invitation_b = db.scalar(select(ParticipantInvitation).where(ParticipantInvitation.participant_id == participant_id, ParticipantInvitation.study_id == study_id).order_by(ParticipantInvitation.id.desc()))
            historical = db.scalar(select(ParticipantInvitation).where(ParticipantInvitation.participant_id == participant_id, ParticipantInvitation.study_id == study_id).order_by(ParticipantInvitation.id.asc()))
            assert invitation_b is not None and invitation_b.consent_bundle_id and invitation_b.consent_bundle_id != bundle_v1
            assert historical is not None and historical.consent_bundle_id == bundle_v1 and historical.accepted_at is not None


def test_first_project_wizard_creates_project_and_study():
    with client:
        auth()
        wizard_page = client.get('/onboarding/first-project')
        assert wizard_page.status_code == 200
        assert 'Launch your first pilot project' in wizard_page.text

        project_code = unique_value('WIZ').upper().replace('_', '-')
        study_code = unique_value('WST').upper().replace('_', '-')
        submit = post_with_csrf(
            '/onboarding/first-project',
            data={
                'project_title': 'Wizard Test Project',
                'project_code': project_code,
                'project_description': 'Created through onboarding wizard.',
                'project_status': 'live',
                'study_title': 'Wizard Test Study',
                'study_code': study_code,
                'study_description': 'Created through onboarding wizard.',
                'study_methodology': 'mixed_method',
                'study_status': 'recruiting',
                'add_starter_activity': 'true',
            },
            follow_redirects=False,
        )
        assert submit.status_code == 303
        detail = client.get(submit.headers['location'])
        assert 'Wizard Test Study' in detail.text
        assert 'Welcome activity' in detail.text


def test_generate_pilot_sample_data_endpoint_is_idempotent():
    with client:
        auth()
        first = post_with_csrf('/pilot/sample-data', follow_redirects=False)
        assert first.status_code == 303
        dashboard = client.get('/')
        assert 'Sample pilot data' in dashboard.text

        second = post_with_csrf('/pilot/sample-data', follow_redirects=False)
        assert second.status_code == 303

        participants_page = client.get('/participants')
        assert 'PILOT-P01' in participants_page.text
        assert 'PILOT-P02' in participants_page.text


def test_participant_enrolment_activity_and_invitation():
    with client:
        auth()
        p = post_with_csrf('/participants', data={'reference': 'P-101', 'name': 'Alex Participant', 'email': 'alex.participant@example.org', 'phone': '', 'status_value': 'prospective', 'consent_status': 'pending', 'communication_preference': 'email', 'tags': 'ward 1', 'notes': ''}, follow_redirects=False)
        assert p.status_code == 303
        participant_id = int(p.headers['location'].rsplit('/', 1)[-1])
        studies = client.get('/studies')
        study_id = int(studies.text.split('/studies/')[1].split('"')[0])
        e = post_with_csrf(f'/studies/{study_id}/enrol', data={'participant_id': participant_id}, follow_redirects=False)
        assert e.status_code == 303
        a = post_with_csrf(f'/studies/{study_id}/activities', data={'title': 'Rate the visit', 'prompt': 'How was it?', 'activity_type': 'rating', 'options': '', 'required': 'true', 'release_offset_days': '1', 'due_offset_days': '3'}, follow_redirects=False)
        assert a.status_code == 303
        invite = post_with_csrf(f'/studies/{study_id}/invite/{participant_id}', follow_redirects=False)
        assert invite.status_code == 303
        outbox = client.get('/outbox')
        assert 'alex.participant@example.org' in outbox.text and 'Invitation:' in outbox.text


def test_researcher_invite_and_admin_pages():
    with client:
        auth()
        p = post_with_csrf('/researchers/invite', data={'name': 'Alex Researcher', 'email': 'alex.researcher@example.org', 'role': 'researcher'}, follow_redirects=False)
        assert p.status_code == 303
        for path in ['/projects', '/studies', '/participants', '/researchers', '/audit', '/outbox']:
            page = client.get(path)
            assert page.status_code == 200, (path, page.text)

def test_participant_accepts_invitation():
    from app.db import SessionLocal
    from app.models import OutboxEmail
    from sqlalchemy import select
    with client:
        auth()
        p = post_with_csrf('/participants', data={'reference': 'P-202', 'name': 'Jamie Resident', 'email': 'jamie@example.org', 'phone': '', 'status_value': 'prospective', 'consent_status': 'pending', 'communication_preference': 'email', 'tags': '', 'notes': ''}, follow_redirects=False)
        participant_id = int(p.headers['location'].rsplit('/', 1)[-1])
        studies = client.get('/studies')
        study_id = int(studies.text.split('/studies/')[1].split('"')[0])
        post_with_csrf(f'/studies/{study_id}/enrol', data={'participant_id': participant_id}, follow_redirects=False)
        post_with_csrf(f'/studies/{study_id}/invite/{participant_id}', follow_redirects=False)
        with SessionLocal() as db:
            email = db.scalar(select(OutboxEmail).where(OutboxEmail.recipient == 'jamie@example.org').order_by(OutboxEmail.id.desc()))
            token = email.body.split('token=')[1].strip()
        page = client.get(f'/join-study?token={token}')
        assert page.status_code == 200 and 'Research invitation' in page.text
        accepted = post_with_csrf('/join-study', data={'consent': 'true'}, follow_redirects=True)
        assert accepted.status_code == 200 and "You're enrolled" in accepted.text


def _prepare_participant_api_portal_context(consent: bool = True, email_suffix: str = 'portal-summary'):
    invitation_token, participant_id, study_id = _create_participant_invitation_for_api(email_suffix)

    if consent:
        with client:
            landing = client.get(f'/join-study?token={invitation_token}', follow_redirects=False)
            assert landing.status_code == 303
            accepted = post_with_csrf('/join-study', data={'consent': 'true'}, follow_redirects=False)
            assert accepted.status_code == 303

    with client:
        exchange = _exchange_participant_api_session(invitation_token)
        assert exchange.status_code == 200
        api_token = exchange.json()['session']['access_token']

    return api_token, participant_id, study_id, invitation_token


def test_participant_api_portal_summary_requires_participant_session():
    with client:
        client.cookies.clear()
        response = client.get('/api/v1/participant/portal', follow_redirects=False)
        assert response.status_code == 401
        assert response.headers.get('www-authenticate') == 'Bearer'


def test_participant_api_profile_consent_and_submission_history_contracts():
    api_token, _participant_id, study_id, _invitation_token = _prepare_participant_api_portal_context(consent=False, email_suffix='mobile-mvp')
    headers = {'Authorization': f'Bearer {api_token}', 'Content-Type': 'application/json'}
    with client:
        profile = client.get('/api/v1/participant/profile', headers={'Authorization': f'Bearer {api_token}'})
        assert profile.status_code == 200
        assert profile.json()['consent_status'] == 'pending'
        assert 'participant_id' not in profile.json()

        accepted = client.post('/api/v1/participant/consent', json={'consent': True}, headers=headers)
        assert accepted.status_code == 200
        assert accepted.json()['consent_status'] == 'granted'

        updated = client.put('/api/v1/participant/profile', json={'communication_preference': 'none'}, headers=headers)
        assert updated.status_code == 200
        assert updated.json()['communication_preference'] == 'none'

        activities = client.get('/api/v1/participant/activities', headers={'Authorization': f'Bearer {api_token}'})
        activity = activities.json()['data'][0]
        submitted = client.post(
            f"/api/v1/participant/activities/{activity['activity_id']}/submit",
            json={'answer': 'A participant-visible history answer', 'choices': []},
            headers={**headers, 'Idempotency-Key': 'history-content-submit'},
        )
        assert submitted.status_code == 200

        history = client.get('/api/v1/participant/submissions', headers={'Authorization': f'Bearer {api_token}'})
        assert history.status_code == 200
        assert history.json()['study_id'] == study_id
        assert history.json()['pagination']['limit'] == 50
        history_item = history.json()['data'][0]
        assert history_item['answer'] == 'A participant-visible history answer'
        assert history_item['activity_prompt'] == activity['prompt']
        assert history_item['study_title']
        assert history_item['project_title']
        assert history_item['evidence'] == []


def test_participant_api_portal_summary_cookie_only_session_does_not_authenticate_mobile_api():
    _api_token, _participant_id, _study_id, invitation_token = _prepare_participant_api_portal_context(
        consent=True,
        email_suffix='portal-summary-cookie-only',
    )

    with client:
        landing = client.get(f'/join-study?token={invitation_token}', follow_redirects=False)
        assert landing.status_code == 303

        cookie_only = client.get('/api/v1/participant/portal', follow_redirects=False)
        assert cookie_only.status_code == 401
        assert cookie_only.headers.get('www-authenticate') == 'Bearer'


def test_participant_api_portal_summary_missing_bearer_with_html_accept_returns_json_challenge_without_csrf_cookie():
    with client:
        response = client.get(
            '/api/v1/participant/portal',
            headers={'Accept': 'text/html'},
            follow_redirects=False,
        )
        assert response.status_code == 401
        assert response.headers.get('www-authenticate') == 'Bearer'
        assert response.headers.get('content-type', '').startswith('application/json')
        assert response.json() == {'detail': 'Invalid or expired participant API credentials.'}
        assert 'csrf_session=' not in (response.headers.get('set-cookie') or '')


def test_participant_api_portal_summary_rejects_unaccepted_invitation_session():
    api_token, _participant_id, _study_id, _invitation_token = _prepare_participant_api_portal_context(
        consent=False,
        email_suffix='portal-summary-unaccepted',
    )

    with client:
        response = client.get(
            '/api/v1/participant/portal',
            headers={'Authorization': f'Bearer {api_token}'},
            follow_redirects=False,
        )
        assert response.status_code == 403


def test_participant_api_portal_summary_returns_contract_shaped_payload_for_accepted_participant():
    from app.models import Activity

    api_token, participant_id, study_id, invitation_token = _prepare_participant_api_portal_context(
        consent=True,
        email_suffix='portal-summary-accepted',
    )

    with SessionLocal() as db:
        first_activity = db.scalar(
            select(Activity)
            .where(Activity.study_id == study_id)
            .order_by(Activity.position.asc(), Activity.id.asc())
        )
        assert first_activity is not None
        activity_id = first_activity.id
        unanswered_activity = Activity(
            organisation_id=first_activity.organisation_id,
            study_id=study_id,
            title='Unanswered portal activity',
            prompt='Please answer later',
            activity_type='long_text',
            required=True,
            position=(first_activity.position or 1) + 100,
            release_offset_days=0,
            due_offset_days=None,
        )
        db.add(unanswered_activity)
        db.commit()
        unanswered_activity_id = unanswered_activity.id

    with client:
        # Keep portal cookie session for existing write routes while asserting API bearer auth.
        landing = client.get(f'/join-study?token={invitation_token}', follow_redirects=False)
        assert landing.status_code == 303
        accepted = post_with_csrf('/join-study', data={'consent': 'true'}, follow_redirects=False)
        assert accepted.status_code == 303

        draft = post_with_csrf(
            f'/participant-portal/activity/{activity_id}',
            data={'action': 'draft', 'answer': 'draft from portal summary test'},
            follow_redirects=False,
        )
        assert draft.status_code == 303

        sent = post_with_csrf(
            '/participant-portal/message',
            data={'body': 'Hello from portal summary test'},
            follow_redirects=False,
        )
        assert sent.status_code == 303

        summary = client.get(
            '/api/v1/participant/portal',
            headers={'Authorization': f'Bearer {api_token}'},
            follow_redirects=False,
        )
        assert summary.status_code == 200
        assert summary.headers.get('cache-control') == 'no-store'
        body = summary.json()

        assert set(body.keys()) == {'study', 'participant', 'activities', 'responses', 'messages'}
        assert body['study']['study_id'] == study_id
        assert 'participant_id' not in body['participant']

        activity_ids = {item['activity_id'] for item in body['activities']}
        assert activity_id in activity_ids
        assert unanswered_activity_id in activity_ids

        by_activity_id = {item['activity_id']: item for item in body['activities']}
        assert 'response' in by_activity_id[activity_id]
        assert by_activity_id[activity_id]['response']['status'] == 'draft'
        assert 'response' not in by_activity_id[unanswered_activity_id]

        response_entries = {item['activity_id']: item for item in body['responses']}
        assert activity_id in response_entries
        assert unanswered_activity_id not in response_entries
        assert response_entries[activity_id]['status'] == 'draft'
        assert response_entries[activity_id]['value']['answer'] == 'draft from portal summary test'

        assert body['messages']
        assert body['messages'][-1]['sender_type'] == 'participant'
        assert 'Hello from portal summary test' in body['messages'][-1]['body']

        scoped = client.get(
            f'/api/v1/participant/portal?study_id={study_id}',
            headers={'Authorization': f'Bearer {api_token}'},
            follow_redirects=False,
        )
        assert scoped.status_code == 200

        out_of_scope = client.get(
            f'/api/v1/participant/portal?study_id={study_id + 9999}',
            headers={'Authorization': f'Bearer {api_token}'},
            follow_redirects=False,
        )
        assert out_of_scope.status_code == 403


def test_participant_api_portal_summary_rejects_withdrawn_consent_after_historical_acceptance():
    from app.models import Participant

    api_token, participant_id, _study_id, _invitation_token = _prepare_participant_api_portal_context(
        consent=True,
        email_suffix='portal-summary-consent-withdrawn',
    )

    with SessionLocal() as db:
        participant_row = db.get(Participant, participant_id)
        assert participant_row is not None
        participant_row.consent_status = 'withdrawn'
        db.commit()

    with client:
        denied = client.get(
            '/api/v1/participant/portal',
            headers={'Authorization': f'Bearer {api_token}'},
            follow_redirects=False,
        )
        assert denied.status_code == 403
        assert denied.headers.get('cache-control') != 'no-store'
        assert denied.json() == {'detail': 'Participant consent is no longer active.'}
        assert set(denied.json().keys()) == {'detail'}


def test_participant_api_portal_summary_rejects_missing_enrolment_after_session_issued():
    from app.models import StudyEnrolment

    api_token, participant_id, study_id, _invitation_token = _prepare_participant_api_portal_context(
        consent=True,
        email_suffix='portal-summary-no-enrolment',
    )

    with SessionLocal() as db:
        enrolment = db.scalar(
            select(StudyEnrolment).where(
                StudyEnrolment.study_id == study_id,
                StudyEnrolment.participant_id == participant_id,
            )
        )
        assert enrolment is not None
        db.delete(enrolment)
        db.commit()

    with client:
        denied = client.get(
            '/api/v1/participant/portal',
            headers={'Authorization': f'Bearer {api_token}'},
            follow_redirects=False,
        )
        assert denied.status_code == 403
        assert denied.json() == {'detail': 'Participant is not enrolled in this study.'}
        assert set(denied.json().keys()) == {'detail'}


def test_password_reset_token_is_exchanged_and_replay_is_blocked():
    from app.models import OutboxEmail
    with client:
        client.cookies.clear()
        issued = post_with_csrf('/forgot-password', data={'email': 'admin@politis.local'}, follow_redirects=False)
        assert issued.status_code == 200
        with SessionLocal() as db:
            email = db.scalar(
                select(OutboxEmail)
                .where(OutboxEmail.recipient == 'admin@politis.local')
                .order_by(OutboxEmail.id.desc())
            )
            assert email is not None
            token = email.body.split('token=')[1].strip()

        exchanged = client.get(f'/reset-password?token={token}', follow_redirects=False)
        assert exchanged.status_code == 303
        assert exchanged.headers['location'] == '/reset-password'

        clean_page = client.get('/reset-password')
        assert clean_page.status_code == 200
        assert 'Create a new password' in clean_page.text
        assert 'name="token"' not in clean_page.text

        client.cookies.clear()
        replay = client.get(f'/reset-password?token={token}', follow_redirects=True)
        assert replay.status_code == 200
        assert 'invalid or expired' in replay.text


def test_participant_invitation_token_can_create_a_fresh_session_until_revoked():
    from app.models import OutboxEmail, ParticipantInvitation
    from app.security import token_hash
    with client:
        client.cookies.clear()
        auth()
        p = post_with_csrf('/participants', data={'reference': 'P-EX1', 'name': 'Replay Protected', 'email': 'portal.replay@example.org', 'phone': '', 'status_value': 'prospective', 'consent_status': 'pending', 'communication_preference': 'email', 'tags': '', 'notes': ''}, follow_redirects=False)
        participant_id = int(p.headers['location'].rsplit('/', 1)[-1])
        studies = client.get('/studies')
        study_id = int(studies.text.split('/studies/')[1].split('"')[0])
        post_with_csrf(f'/studies/{study_id}/enrol', data={'participant_id': participant_id}, follow_redirects=False)
        post_with_csrf(f'/studies/{study_id}/invite/{participant_id}', follow_redirects=False)
        with SessionLocal() as db:
            email = db.scalar(
                select(OutboxEmail)
                .where(OutboxEmail.recipient == 'portal.replay@example.org')
                .order_by(OutboxEmail.id.desc())
            )
            assert email is not None
            token = email.body.split('token=')[1].strip()

        exchanged = client.get(f'/join-study?token={token}', follow_redirects=False)
        assert exchanged.status_code == 303
        assert exchanged.headers['location'] == '/join-study'

        clean_page = client.get('/join-study')
        assert clean_page.status_code == 200
        assert 'Research invitation' in clean_page.text
        assert 'name="token"' not in clean_page.text

        client.cookies.clear()
        reopened = client.get(f'/join-study?token={token}', follow_redirects=False)
        assert reopened.status_code == 303
        assert reopened.headers['location'] == '/join-study'
        assert client.get('/join-study').status_code == 200

        with SessionLocal() as db:
            invitation = db.scalar(
                select(ParticipantInvitation)
                .where(ParticipantInvitation.token_hash == token_hash(token))
            )
            invitation.revoked_at = now()
            db.commit()

        client.cookies.clear()
        revoked = client.get(f'/join-study?token={token}', follow_redirects=True)
        assert revoked.status_code == 200
        assert 'Invitation unavailable' in revoked.text


def test_researcher_invitation_token_is_exchanged_and_replay_is_blocked():
    from app.models import OutboxEmail
    with client:
        client.cookies.clear()
        auth()
        invite = post_with_csrf('/researchers/invite', data={'name': 'Replay Researcher', 'email': 'invite.replay@example.org', 'role': 'researcher'}, follow_redirects=False)
        assert invite.status_code == 303
        with SessionLocal() as db:
            email = db.scalar(
                select(OutboxEmail)
                .where(OutboxEmail.recipient == 'invite.replay@example.org')
                .order_by(OutboxEmail.id.desc())
            )
            assert email is not None
            token = email.body.split('token=')[1].strip()

        exchanged = client.get(f'/accept-invitation?token={token}', follow_redirects=False)
        assert exchanged.status_code == 303
        assert exchanged.headers['location'] == '/accept-invitation'

        clean_page = client.get('/accept-invitation')
        assert clean_page.status_code == 200
        assert 'Activate your researcher account' in clean_page.text
        assert 'name="token"' not in clean_page.text

        client.cookies.clear()
        replay = client.get(f'/accept-invitation?token={token}', follow_redirects=True)
        assert replay.status_code == 200
        assert 'Invitation unavailable' in replay.text


def test_existing_global_identity_can_accept_second_organisation_membership():
    from app.models import (
        Organisation,
        OrganisationMembership,
        OutboxEmail,
    )
    from app.security import hash_password

    existing_email = f"{unique_value('existing-global')}@example.org"
    existing_password = 'SecurePass123!'
    with client:
        client.cookies.clear()
        auth()
        with SessionLocal() as db:
            owner = db.scalar(
                select(User).where(User.email == 'admin@politis.local')
            )
            second_org = Organisation(
                name=unique_value('Membership organisation'),
                slug=unique_value('membership-org').lower(),
            )
            db.add(second_org)
            db.flush()
            db.add(
                OrganisationMembership(
                    user_id=owner.id,
                    organisation_id=second_org.id,
                    role='owner',
                )
            )
            existing = User(
                organisation_id=owner.organisation_id,
                name='Existing Global User',
                email=existing_email,
                password_hash=hash_password(existing_password),
                role='researcher',
            )
            db.add(existing)
            db.flush()
            db.add(
                OrganisationMembership(
                    user_id=existing.id,
                    organisation_id=owner.organisation_id,
                    role='researcher',
                )
            )
            db.commit()
            second_org_id = second_org.id
            existing_id = existing.id

        switched = post_with_csrf(
            '/organisations/switch',
            data={'organisation_id': second_org_id},
            follow_redirects=False,
        )
        assert switched.status_code == 303
        invited = post_with_csrf(
            '/researchers/invite',
            data={
                'name': 'Existing Global User',
                'email': existing_email,
                'role': 'observer',
            },
            follow_redirects=False,
        )
        assert invited.status_code == 303
        with SessionLocal() as db:
            email = db.scalar(
                select(OutboxEmail)
                .where(OutboxEmail.recipient == existing_email)
                .order_by(OutboxEmail.id.desc())
            )
            token = email.body.split('token=')[1].strip()

        exchanged = client.get(
            f'/accept-invitation?token={token}',
            follow_redirects=True,
        )
        assert exchanged.status_code == 200
        assert 'Existing account password' in exchanged.text
        accepted = post_with_csrf(
            '/accept-invitation',
            data={'password': existing_password},
            follow_redirects=False,
        )
        assert accepted.status_code == 303
        with SessionLocal() as db:
            membership = db.scalar(
                select(OrganisationMembership).where(
                    OrganisationMembership.user_id == existing_id,
                    OrganisationMembership.organisation_id == second_org_id,
                )
            )
            assert membership is not None
            assert membership.role == 'observer'


def test_invalid_status_and_activity_validation():
    with client:
        auth()
        r = post_with_csrf('/projects', data={'title':'Invalid','code':'BAD-1','status_value':'nonsense'})
        assert r.status_code == 400
        from app.db import SessionLocal
        from app.models import Project
        from sqlalchemy import select
        with SessionLocal() as db:
            project_id = db.scalar(select(Project.id).order_by(Project.id.asc()))
        study = post_with_csrf(f'/projects/{project_id}/studies', data={'title':'Validation study','code':'VAL-1','methodology':'diary','status_value':'draft'}, follow_redirects=False)
        assert study.status_code == 303
        study_id = int(study.headers['location'].split('/')[-1])
        r = post_with_csrf(f'/studies/{study_id}/activities', data={'title':'Bad choice','activity_type':'single_choice','options':'Only one','release_offset_days':'0','due_offset_days':'0','required':'true'})
        assert r.status_code == 400
        duplicate_options = post_with_csrf(
            f'/studies/{study_id}/activities',
            data={
                'title': 'Duplicate ranking',
                'activity_type': 'ranking',
                'options': 'Bus\nTrain\nBus',
                'release_offset_days': '0',
                'due_offset_days': '2',
            },
        )
        assert duplicate_options.status_code == 400
        assert duplicate_options.json() == {'detail': 'Activity options must be unique.'}
        invalid_methodology = post_with_csrf(
            f'/studies/{study_id}/edit',
            data={'title':'Validation study','methodology':'unsupported','status_value':'draft'},
        )
        assert invalid_methodology.status_code == 400
        valid_activity = post_with_csrf(
            f'/studies/{study_id}/activities',
            data={'title':'Valid activity','activity_type':'long_text','release_offset_days':'0','due_offset_days':'2'},
            follow_redirects=False,
        )
        assert valid_activity.status_code == 303
        from app.models import Activity
        with SessionLocal() as db:
            activity_id = db.scalar(select(Activity.id).where(Activity.study_id == study_id))
        invalid_activity_edit = post_with_csrf(
            f'/activities/{activity_id}/edit',
            data={'title':'Changed','activity_type':'unsupported','release_offset_days':'0','due_offset_days':'2'},
        )
        assert invalid_activity_edit.status_code == 400
        invalid_participant = post_with_csrf(
            '/participants',
            data={
                'reference':'BAD-COMMS',
                'name':'Invalid Comms',
                'status_value':'prospective',
                'consent_status':'pending',
                'communication_preference':'carrier_pigeon',
            },
        )
        assert invalid_participant.status_code == 400


def test_navigation_active_state_and_mobile_safe_markup():
    with client:
        auth()
        html = client.get('/projects').text
        assert 'class="active" href="/projects"' in html
        assert 'aria-label="Primary navigation"' in html


def test_participant_portal_draft_submit_and_message(monkeypatch):
    from io import BytesIO
    import app.main as main_module
    from app.db import SessionLocal
    from app.models import Activity, ActivityResponse, EvidenceFile, OutboxEmail, ParticipantMessage, Study
    from sqlalchemy import select
    with client:
        auth()
        p = post_with_csrf('/participants', data={'reference':'P-303','name':'Portal User','email':'portal@example.org','phone':'','status_value':'prospective','consent_status':'pending','communication_preference':'email','tags':'','notes':''}, follow_redirects=False)
        participant_id = int(p.headers['location'].rsplit('/',1)[-1])
        with SessionLocal() as db:
            first_activity=db.scalar(select(Activity).order_by(Activity.id.asc()))
            study_id=first_activity.study_id
            activity_id=first_activity.id
        post_with_csrf(f'/studies/{study_id}/enrol', data={'participant_id':participant_id})
        post_with_csrf(f'/studies/{study_id}/invite/{participant_id}')
        with SessionLocal() as db:
            email=db.scalar(select(OutboxEmail).where(OutboxEmail.recipient=='portal@example.org').order_by(OutboxEmail.id.desc()))
            token=email.body.split('token=')[1].strip()
        client.get(f'/join-study?token={token}')
        post_with_csrf('/join-study', data={'consent':'true'})
        with SessionLocal() as db:
            study_row = db.get(Study, study_id)
            study_row.start_at = now() + timedelta(days=1)
            db.commit()
        upcoming_portal = client.get('/participant-portal')
        assert upcoming_portal.status_code == 200
        assert 'will be available from' in upcoming_portal.text
        blocked = post_with_csrf(
            f'/participant-portal/activity/{activity_id}',
            data={'action':'draft','answer':'too early'},
            follow_redirects=False,
        )
        assert blocked.status_code == 409
        with SessionLocal() as db:
            study_row = db.get(Study, study_id)
            study_row.start_at = None
            db.commit()
        portal=client.get('/participant-portal')
        assert portal.status_code==200 and 'Your activities' in portal.text
        evidence_files_before = set(Path(settings.local_storage_path).glob('*'))

        def fail_activity_audit(*_args, **_kwargs):
            raise RuntimeError('simulated database workflow failure')

        with monkeypatch.context() as patch:
            patch.setattr(main_module, 'audit', fail_activity_audit)
            with pytest.raises(RuntimeError, match='simulated database workflow failure'):
                post_with_csrf(
                    f'/participant-portal/activity/{activity_id}',
                    data={'action':'draft','answer':''},
                    files={'upload':('cleanup.txt',BytesIO(b'ordinary evidence'),'text/plain')},
                    follow_redirects=False,
                )
        assert set(Path(settings.local_storage_path).glob('*')) == evidence_files_before
        with SessionLocal() as db:
            assert db.scalar(select(EvidenceFile).where(EvidenceFile.participant_id == participant_id, EvidenceFile.activity_id == activity_id)) is None
            assert db.scalar(select(ActivityResponse).where(ActivityResponse.participant_id == participant_id, ActivityResponse.activity_id == activity_id)) is None

        infected = post_with_csrf(
            f'/participant-portal/activity/{activity_id}',
            data={'action':'draft','answer':''},
            files={'upload':('unsafe.txt',BytesIO(b'EICAR-STANDARD-ANTIVIRUS-TEST-FILE'),'text/plain')},
            follow_redirects=False,
        )
        assert infected.status_code == 400
        with SessionLocal() as db:
            assert db.scalar(select(EvidenceFile).where(EvidenceFile.participant_id == participant_id, EvidenceFile.activity_id == activity_id)) is None
            assert db.scalar(select(ActivityResponse).where(ActivityResponse.participant_id == participant_id, ActivityResponse.activity_id == activity_id)) is None
        draft=post_with_csrf(f'/participant-portal/activity/{activity_id}', data={'action':'draft','answer':'draft answer'}, follow_redirects=False)
        assert draft.status_code==303
        submit=post_with_csrf(f'/participant-portal/activity/{activity_id}', data={'action':'submit','answer':'final answer'}, follow_redirects=False)
        assert submit.status_code==303
        late_edit=post_with_csrf(f'/participant-portal/activity/{activity_id}', data={'action':'draft','answer':'changed after submit'}, follow_redirects=False)
        assert late_edit.status_code==409
        msg=post_with_csrf('/participant-portal/message', data={'body':'Hello research team'}, follow_redirects=False)
        assert msg.status_code==303
        with SessionLocal() as db:
            response=db.scalar(select(ActivityResponse).where(ActivityResponse.participant_id==participant_id,ActivityResponse.activity_id==activity_id))
            assert response.status=='submitted' and 'final answer' in response.value_json
            assert 'changed after submit' not in response.value_json
            assert db.scalar(select(ParticipantMessage).where(ParticipantMessage.participant_id==participant_id)) is not None


def test_participant_website_surfaces_account_privacy_controls_and_no_store():
    _prepare_participant_api_activity_response_context('website-controls')

    with client:
        portal = client.get('/participant-portal', follow_redirects=False)
        assert portal.status_code == 200
        assert portal.headers.get('cache-control') == 'no-store'
        assert 'Privacy and control' in portal.text
        assert 'Withdraw and delete my active study data' in portal.text
        assert 'Withdraw from this study' in portal.text
        assert 'Citizen Centric' in portal.text
        assert re.search(r'\bPCIP\b', portal.text, re.IGNORECASE) is None


def test_participant_website_sign_out_revokes_session_and_clears_cookie():
    _prepare_participant_api_activity_response_context('website-sign-out')

    with client:
        signed_out = post_with_csrf('/participant-portal/sign-out', follow_redirects=False)
        assert signed_out.status_code == 303
        assert signed_out.headers['location'] == '/join-study'
        assert 'public_auth_session=' in (signed_out.headers.get('set-cookie') or '')
        portal = client.get('/participant-portal', follow_redirects=False)
        assert portal.status_code == 303
        assert portal.headers['location'] == '/join-study'


def test_participant_website_data_export_is_minimised_scoped_audited_and_no_store():
    from app.models import ActivityResponse, AuditEvent, EvidenceFile, Participant, ParticipantMessage, Study

    context = _prepare_participant_api_activity_response_context('website-data-export')

    with client:
        drafted = post_with_csrf(
            f"/participant-portal/activity/{context['activity_id']}",
            data={'action': 'draft', 'answer': 'My participant response'},
            follow_redirects=False,
        )
        assert drafted.status_code == 303
        messaged = post_with_csrf(
            '/participant-portal/message',
            data={'body': 'My visible participant message'},
            follow_redirects=False,
        )
        assert messaged.status_code == 303

    with SessionLocal() as db:
        participant_row = db.get(Participant, context['participant_id'])
        study_row = db.get(Study, context['study_id'])
        assert participant_row is not None
        assert study_row is not None
        participant_row.tags = 'internal segmentation tag'
        participant_row.notes = 'internal researcher note'
        participant_row.demographics_json = '{"sensitive_internal_field": true}'
        response_row = db.scalar(
            select(ActivityResponse).where(
                ActivityResponse.activity_id == context['activity_id'],
                ActivityResponse.participant_id == context['participant_id'],
            )
        )
        assert response_row is not None
        evidence_row = EvidenceFile(
            organisation_id=participant_row.organisation_id,
            study_id=context['study_id'],
            activity_id=context['activity_id'],
            participant_id=context['participant_id'],
            response_id=response_row.id,
            original_name='my-photo.jpg',
            stored_name=f"private/storage/{unique_value('export-evidence')}.jpg",
            content_type='image/jpeg',
            size_bytes=1234,
            sha256_hex='a' * 64,
            scan_status='clean',
            scan_detail='internal scanner detail',
            storage_provider='azure_blob',
            blob_uri='https://storage.example.invalid/private-object',
        )
        db.add(evidence_row)
        db.add(
            ParticipantMessage(
                organisation_id=participant_row.organisation_id,
                study_id=context['study_id'],
                participant_id=context['participant_id'],
                sender_type='researcher',
                body='Internal note must not be exported',
                internal_note=True,
            )
        )
        other_study = Study(
            organisation_id=study_row.organisation_id,
            project_id=study_row.project_id,
            title='Other study outside export scope',
            code=unique_value('OTHER-EXPORT').upper(),
            description='Outside current participant session scope.',
            methodology=study_row.methodology,
            status=study_row.status,
            created_by_id=study_row.created_by_id,
        )
        db.add(other_study)
        db.flush()
        db.add(
            ParticipantMessage(
                organisation_id=participant_row.organisation_id,
                study_id=other_study.id,
                participant_id=context['participant_id'],
                sender_type='researcher',
                body='Other study message must not be exported',
                internal_note=False,
            )
        )
        other_participant = Participant(
            organisation_id=participant_row.organisation_id,
            reference=unique_value('OTHER-PARTICIPANT').upper(),
            name='Other Participant Must Not Be Exported',
            email=f"{unique_value('other-export')}@example.org",
            status='active',
            consent_status='granted',
            communication_preference='email',
            created_by_id=study_row.created_by_id,
        )
        db.add(other_participant)
        db.flush()
        db.add(
            ParticipantMessage(
                organisation_id=participant_row.organisation_id,
                study_id=context['study_id'],
                participant_id=other_participant.id,
                sender_type='participant',
                body='Other participant message must not be exported',
                internal_note=False,
            )
        )
        db.commit()

    with client:
        exported = post_with_csrf('/participant-portal/privacy/data-export', follow_redirects=False)
        assert exported.status_code == 200
        assert exported.headers.get('cache-control') == 'no-store'
        assert exported.headers.get('content-disposition') == 'attachment; filename="citizen-centric-my-data.json"'
        payload = exported.json()
        assert payload['application_name'] == 'Citizen Centric'
        assert payload['scope'] == 'current_study'
        assert payload['study']['title'] != 'Other study outside export scope'
        assert payload['activity_responses'][0]['answer'] == 'My participant response'
        assert payload['evidence_files'][0]['filename'] == 'my-photo.jpg'
        assert any(message['body'] == 'My visible participant message' for message in payload['messages'])

    raw_export = exported.text
    for excluded in [
        'organisation_id',
        'participant_id',
        'stored_name',
        'blob_uri',
        'sha256_hex',
        'scan_detail',
        'internal researcher note',
        'internal segmentation tag',
        'sensitive_internal_field',
        'Internal note must not be exported',
        'Other study message must not be exported',
        'Other Participant Must Not Be Exported',
        'Other participant message must not be exported',
    ]:
        assert excluded not in raw_export

    with SessionLocal() as db:
        audit_row = db.scalar(
            select(AuditEvent)
            .where(
                AuditEvent.action == 'privacy.participant_self_exported',
                AuditEvent.entity_id == str(context['participant_id']),
            )
            .order_by(AuditEvent.id.desc())
        )
        assert audit_row is not None
        assert audit_row.detail == str(context['study_id'])


def test_participant_website_deletion_request_removes_active_study_data_without_retaining_reason():
    from app.models import Participant, ParticipantPrivacyRequest

    context = _prepare_participant_api_activity_response_context('website-deletion')

    with client:
        requested = post_with_csrf(
            '/participant-portal/privacy/deletion-request',
            data={'confirmed': 'true'},
            follow_redirects=False,
        )
        assert requested.status_code == 303
        assert requested.headers['location'] == '/join-study'

    with SessionLocal() as db:
        participant_row = db.get(Participant, context['participant_id'])
        assert participant_row is not None
        request_row = db.scalar(select(ParticipantPrivacyRequest).order_by(ParticipantPrivacyRequest.id.desc()))
        assert request_row is not None
        assert request_row.status == 'completed'
        assert request_row.study_id == context['study_id']


def test_participant_website_withdrawal_revokes_portal_access_and_updates_consent():
    from app.models import Participant, StudyEnrolment

    context = _prepare_participant_api_activity_response_context('website-withdrawal')

    with client:
        withdrawn = post_with_csrf(
            '/participant-portal/privacy/withdrawal-request',
            data={'confirmed': 'true'},
            follow_redirects=False,
        )
        assert withdrawn.status_code == 303
        assert withdrawn.headers['location'] == '/join-study'
        assert 'public_auth_session=' in (withdrawn.headers.get('set-cookie') or '')
        unavailable = client.get('/participant-portal', follow_redirects=False)
        assert unavailable.status_code == 303
        assert unavailable.headers['location'] == '/join-study'
        revoked_api = client.get(
            '/api/v1/participant/session',
            headers={'Authorization': f"Bearer {context['api_token']}"},
            follow_redirects=False,
        )
        assert revoked_api.status_code == 401

    with SessionLocal() as db:
        participant_row = db.get(Participant, context['participant_id'])
        assert participant_row is not None
        assert participant_row.consent_status == 'granted'
        enrolment = db.scalar(
            select(StudyEnrolment).where(
                StudyEnrolment.study_id == context['study_id'],
                StudyEnrolment.participant_id == context['participant_id'],
            )
        )
        assert enrolment is not None
        assert enrolment.status == 'withdrawn'


def test_participant_website_evidence_is_scoped_screened_and_downloadable_when_clean(monkeypatch):
    from io import BytesIO
    import app.main as main_module
    from app.models import ActivityResponse, EvidenceFile

    first = _prepare_participant_api_activity_response_context('website-evidence-a')
    monkeypatch.setattr(main_module, 'scan_file', lambda _path: ('clean', 'No threats found'))

    with client:
        mismatch = post_with_csrf(
            f"/participant-portal/activity/{first['activity_id']}",
            data={'action': 'draft', 'answer': 'mismatch'},
            files={'upload': ('mismatch.txt', BytesIO(b'not an image'), 'image/png')},
            follow_redirects=False,
        )
        assert mismatch.status_code == 415

        uploaded = post_with_csrf(
            f"/participant-portal/activity/{first['activity_id']}",
            data={'action': 'draft', 'answer': 'evidence note'},
            files={'upload': ('participant-note.txt', BytesIO(b'participant evidence'), 'text/plain')},
            follow_redirects=False,
        )
        assert uploaded.status_code == 303

        portal = client.get('/participant-portal')
        assert 'Attached evidence' in portal.text
        assert 'participant-note.txt' in portal.text

    with SessionLocal() as db:
        response_row = db.scalar(
            select(ActivityResponse).where(
                ActivityResponse.activity_id == first['activity_id'],
                ActivityResponse.participant_id == first['participant_id'],
            )
        )
        assert response_row is not None
        evidence_id = json.loads(response_row.value_json)['evidence_id']
        evidence_row = db.get(EvidenceFile, evidence_id)
        assert evidence_row is not None
        assert evidence_row.scan_status == 'clean'

    with client:
        status = client.get(f'/participant-portal/evidence/{evidence_id}/status')
        assert status.status_code == 200
        assert status.headers.get('cache-control') == 'no-store'
        assert status.json() == {'evidence_id': evidence_id, 'status': 'clean', 'downloadable': True}
        downloaded = client.get(f'/participant-portal/evidence/{evidence_id}')
        assert downloaded.status_code == 200
        assert downloaded.headers.get('cache-control') == 'no-store'
        assert downloaded.content == b'participant evidence'

    second = _prepare_participant_api_activity_response_context('website-evidence-b')
    assert second['participant_id'] != first['participant_id']
    with client:
        blocked = client.get(f'/participant-portal/evidence/{evidence_id}/status')
        assert blocked.status_code == 404


def test_bulk_import_editing_and_password_reset_request():
    from io import BytesIO
    with client:
        auth()
        csv_data=b'reference,name,email,phone,tags\nB-1,Bulk Person,bulk@example.org,,ward 2\n'
        r=post_with_csrf('/participants/import', files={'file':('participants.csv',BytesIO(csv_data),'text/csv')}, follow_redirects=False)
        assert r.status_code==303
        page=client.get('/participants?q=Bulk')
        assert 'Bulk Person' in page.text
        reset=post_with_csrf('/forgot-password', data={'email':'admin@politis.local'})
        assert reset.status_code==200 and 'reset link has been issued' in reset.text


def test_bulk_import_rejects_invalid_email_and_oversized_file(monkeypatch):
    from io import BytesIO
    import app.main as main_module

    with client:
        auth()
        invalid_email = b'reference,name,email\nCSV-BAD-1,Bad Email,not-an-email\n'
        response = post_with_csrf(
            '/participants/import',
            files={'file':('participants.csv',BytesIO(invalid_email),'text/csv')},
        )
        assert response.status_code == 400

        monkeypatch.setattr(main_module, 'MAX_CSV_IMPORT_BYTES', 32)
        oversized = b'reference,name\nCSV-BIG-1,' + (b'x' * 64) + b'\n'
        response = post_with_csrf(
            '/participants/import',
            files={'file':('participants.csv',BytesIO(oversized),'text/csv')},
        )
        assert response.status_code == 413


def test_admin_can_export_participant_data_and_audit_event():
    from app.models import AuditEvent
    with client:
        client.cookies.clear()
        auth()
        created = post_with_csrf(
            '/participants',
            data={
                'reference': 'PRIV-EXP-1',
                'name': 'Privacy Export',
                'email': 'privacy.export@example.org',
                'phone': '',
                'status_value': 'prospective',
                'consent_status': 'pending',
                'communication_preference': 'email',
                'tags': 'gdpr',
                'notes': 'export me',
            },
            follow_redirects=False,
        )
        participant_id = int(created.headers['location'].rsplit('/', 1)[-1])

        export = client.get(f'/participants/{participant_id}/export')
        assert export.status_code == 200
        assert export.headers.get('content-disposition', '').startswith('attachment;')
        payload = export.json()
        assert payload['participant']['id'] == participant_id
        assert payload['participant']['email'] == 'privacy.export@example.org'

        with SessionLocal() as db:
            event = db.scalar(
                select(AuditEvent)
                .where(AuditEvent.action == 'privacy.participant_exported', AuditEvent.entity_id == str(participant_id))
                .order_by(AuditEvent.id.desc())
            )
            assert event is not None


def test_researcher_is_blocked_from_admin_privacy_functions():
    from app.models import User
    from app.security import hash_password
    with client:
        client.cookies.clear()
        auth()
        participant = post_with_csrf(
            '/participants',
            data={
                'reference': 'PRIV-BLOCK-1',
                'name': 'Privacy Block',
                'email': 'privacy.block@example.org',
                'phone': '',
                'status_value': 'prospective',
                'consent_status': 'pending',
                'communication_preference': 'email',
                'tags': '',
                'notes': '',
            },
            follow_redirects=False,
        )
        participant_id = int(participant.headers['location'].rsplit('/', 1)[-1])

        researcher_email = f"{unique_value('privacy-researcher')}@example.org"
        researcher_password = 'SecurePass123!'
        with SessionLocal() as db:
            owner = db.scalar(select(User).where(User.email == 'admin@politis.local'))
            db.add(User(organisation_id=owner.organisation_id, name='Privacy Researcher', email=researcher_email, password_hash=hash_password(researcher_password), role='researcher'))
            db.commit()

        client.cookies.clear()
        login_response = login_as(researcher_email, researcher_password)
        assert login_response.status_code == 303

        assert client.get(f'/participants/{participant_id}/export').status_code == 403
        assert post_with_csrf(f'/participants/{participant_id}/privacy/delete-request', follow_redirects=False).status_code == 403
        assert post_with_csrf('/privacy/retention/apply', follow_redirects=False).status_code == 403


def test_privacy_deletion_workflow_hard_deletes_without_related_records():
    from app.models import Participant, ParticipantPrivacyRequest
    with client:
        client.cookies.clear()
        auth()
        created = post_with_csrf(
            '/participants',
            data={
                'reference': 'PRIV-DEL-1',
                'name': 'Delete Candidate',
                'email': 'delete.candidate@example.org',
                'phone': '',
                'status_value': 'prospective',
                'consent_status': 'pending',
                'communication_preference': 'email',
                'tags': '',
                'notes': '',
            },
            follow_redirects=False,
        )
        participant_id = int(created.headers['location'].rsplit('/', 1)[-1])
        with SessionLocal() as db:
            participant_row = db.get(Participant, participant_id)
            assert participant_row is not None
            organisation_id = participant_row.organisation_id

        start = post_with_csrf(f'/participants/{participant_id}/privacy/delete-request', follow_redirects=False)
        assert start.status_code == 303

        detail = client.get(f'/participants/{participant_id}')
        token_match = re.search(r'name="workflow_token" value="([^"]+)"', detail.text)
        assert token_match is not None
        assert 'Delete participant and associated personal data' in detail.text
        assert 'Auto (delete when safe, anonymise when related records exist)' not in detail.text
        workflow_token = token_match.group(1)

        execute = post_with_csrf(
            f'/participants/{participant_id}/privacy/delete-execute',
            data={'workflow_token': workflow_token, 'mode': 'delete'},
            follow_redirects=False,
        )
        assert execute.status_code == 303
        assert execute.headers['location'] == '/participants'

        with SessionLocal() as db:
            row = db.get(Participant, participant_id)
            assert row is None
            lifecycle = db.scalar(
                select(ParticipantPrivacyRequest)
                .where(
                    ParticipantPrivacyRequest.organisation_id == organisation_id,
                    ParticipantPrivacyRequest.request_type == 'deletion',
                    ParticipantPrivacyRequest.scope == 'account',
                )
                .order_by(ParticipantPrivacyRequest.id.desc())
            )
            assert lifecycle is not None
            assert lifecycle.status == 'completed'
            assert lifecycle.participant_id is None


def test_privacy_anonymisation_workflow_remains_explicit_when_related_records_exist():
    from app.models import AuditEvent, Participant
    with client:
        client.cookies.clear()
        auth()
        created = post_with_csrf(
            '/participants',
            data={
                'reference': 'PRIV-ANON-1',
                'name': 'Anon Candidate',
                'email': 'anon.candidate@example.org',
                'phone': '',
                'status_value': 'prospective',
                'consent_status': 'pending',
                'communication_preference': 'email',
                'tags': '',
                'notes': 'sensitive',
            },
            follow_redirects=False,
        )
        participant_id = int(created.headers['location'].rsplit('/', 1)[-1])
        studies = client.get('/studies')
        study_id = int(studies.text.split('/studies/')[1].split('"')[0])
        post_with_csrf(f'/studies/{study_id}/enrol', data={'participant_id': participant_id}, follow_redirects=False)

        post_with_csrf(f'/participants/{participant_id}/privacy/delete-request', follow_redirects=False)
        detail = client.get(f'/participants/{participant_id}')
        token_match = re.search(r'name="workflow_token" value="([^"]+)"', detail.text)
        assert token_match is not None
        workflow_token = token_match.group(1)

        execute = post_with_csrf(
            f'/participants/{participant_id}/privacy/delete-execute',
            data={'workflow_token': workflow_token, 'mode': 'anonymise'},
            follow_redirects=False,
        )
        assert execute.status_code == 303

        with SessionLocal() as db:
            row = db.get(Participant, participant_id)
            assert row is not None
            assert row.email is None
            assert row.phone is None
            assert row.name.startswith('Anonymised Participant')
            assert row.reference.startswith('ANON-')
            event = db.scalar(
                select(AuditEvent)
                .where(AuditEvent.action == 'privacy.participant_anonymised', AuditEvent.entity_id == str(participant_id))
                .order_by(AuditEvent.id.desc())
            )
            assert event is not None


def test_researcher_privacy_delete_uses_account_lifecycle_after_submissions_and_prior_request():
    """Website deletion must use the same full account lifecycle as the app."""
    from app.models import (
        ActivityResponse,
        AuditEvent,
        EvidenceFile,
        Participant,
        ParticipantAppAccessCode,
        ParticipantInvitation,
        ParticipantMessage,
        ParticipantPrivacyRequest,
        PublicAuthSession,
        StudyEnrolment,
    )
    from app.security import token_hash

    context = _prepare_participant_api_activity_response_context('researcher-privacy-delete')
    unaffected = _prepare_participant_api_activity_response_context('researcher-privacy-untouched')
    with client:
        submitted = client.post(
            f"/api/v1/participant/activities/{context['activity_id']}/submit",
            json={'answer': 'Synthetic submitted researcher deletion response', 'choices': []},
            headers={'Authorization': f"Bearer {context['api_token']}"},
            follow_redirects=False,
        )
        assert submitted.status_code == 200
        response_id = submitted.json()['response_id']

    with SessionLocal() as db:
        historical = ParticipantPrivacyRequest(
            organisation_id=context['organisation_id'],
            participant_id=context['participant_id'],
            study_id=context['study_id'],
            request_type='withdrawal',
            scope='study',
            status='completed',
            categories_json='["study_access"]',
            completed_at=now(),
        )
        db.add(historical)
        db.add(ParticipantMessage(
            organisation_id=context['organisation_id'], study_id=context['study_id'],
            participant_id=context['participant_id'], sender_type='participant',
            body='Synthetic researcher-deletion message',
        ))
        db.add(EvidenceFile(
            organisation_id=context['organisation_id'], study_id=context['study_id'],
            activity_id=context['activity_id'], participant_id=context['participant_id'],
            response_id=response_id, original_name='synthetic-delete.txt',
            stored_name='synthetic-researcher-delete-evidence.txt', content_type='text/plain',
        ))
        db.add(ParticipantAppAccessCode(
            organisation_id=context['organisation_id'], participant_invitation_id=context['invitation_id'],
            code_hash=token_hash('synthetic-researcher-delete-code'),
            expires_at=now() + timedelta(minutes=30),
        ))
        db.commit()
        historical_id = historical.id

    with client:
        client.cookies.clear()
        assert auth().status_code == 303
        started = post_with_csrf(
            f"/participants/{context['participant_id']}/privacy/delete-request",
            follow_redirects=False,
        )
        assert started.status_code == 303
        detail = client.get(f"/participants/{context['participant_id']}")
        token_match = re.search(r'name="workflow_token" value="([^"]+)"', detail.text)
        assert token_match is not None
        deleted = post_with_csrf(
            f"/participants/{context['participant_id']}/privacy/delete-execute",
            data={'workflow_token': token_match.group(1), 'mode': 'delete'},
            follow_redirects=False,
        )
        assert deleted.status_code == 303
        assert deleted.headers['location'] == '/participants'
        assert client.get(
            '/api/v1/participant/activities',
            headers={'Authorization': f"Bearer {context['api_token']}"},
            follow_redirects=False,
        ).status_code == 401

    with SessionLocal() as db:
        assert db.get(Participant, context['participant_id']) is None
        assert db.get(Participant, unaffected['participant_id']) is not None
        assert db.scalar(select(ActivityResponse).where(ActivityResponse.participant_id == context['participant_id'])) is None
        assert db.scalar(select(EvidenceFile).where(EvidenceFile.participant_id == context['participant_id'])) is None
        assert db.scalar(select(ParticipantMessage).where(ParticipantMessage.participant_id == context['participant_id'])) is None
        assert db.scalar(select(StudyEnrolment).where(StudyEnrolment.participant_id == context['participant_id'])) is None
        assert db.scalar(select(ParticipantInvitation).where(ParticipantInvitation.participant_id == context['participant_id'])) is None
        assert db.scalar(select(ParticipantAppAccessCode).where(ParticipantAppAccessCode.participant_invitation_id == context['invitation_id'])) is None
        assert db.scalar(select(PublicAuthSession).where(PublicAuthSession.participant_invitation_id == context['invitation_id'])) is None
        assert db.get(ParticipantPrivacyRequest, historical_id).participant_id is None
        lifecycle_rows = db.scalars(
            select(ParticipantPrivacyRequest).where(
                ParticipantPrivacyRequest.organisation_id == context['organisation_id'],
                ParticipantPrivacyRequest.participant_id.is_(None),
                ParticipantPrivacyRequest.request_type == 'deletion',
            )
        ).all()
        assert any(row.status == 'completed' and row.scope == 'account' for row in lifecycle_rows)
        assert db.scalar(select(AuditEvent).where(
            AuditEvent.action == 'privacy.participant_anonymised',
            AuditEvent.entity_id == str(context['participant_id']),
        )) is None


def test_researcher_privacy_delete_reports_retention_review_without_claiming_success():
    from app.models import Participant, ParticipantPrivacyRequest, StudyGovernance

    context = _prepare_participant_api_activity_response_context('researcher-privacy-retention')
    with SessionLocal() as db:
        governance = db.scalar(select(StudyGovernance).where(StudyGovernance.study_id == context['study_id']))
        if governance is None:
            governance = StudyGovernance(
                organisation_id=context['organisation_id'], study_id=context['study_id'],
            )
            db.add(governance)
        original_exception = governance.deletion_retention_exception or ''
        governance.deletion_retention_exception = 'Controller retention decision requires review.'
        db.commit()

    with client:
        client.cookies.clear()
        assert auth().status_code == 303
        assert post_with_csrf(
            f"/participants/{context['participant_id']}/privacy/delete-request",
            follow_redirects=False,
        ).status_code == 303
        detail = client.get(f"/participants/{context['participant_id']}")
        token_match = re.search(r'name="workflow_token" value="([^"]+)"', detail.text)
        assert token_match is not None
        result = post_with_csrf(
            f"/participants/{context['participant_id']}/privacy/delete-execute",
            data={'workflow_token': token_match.group(1), 'mode': 'delete'},
            follow_redirects=False,
        )
        assert result.status_code == 303
        assert result.headers['location'] == f"/participants/{context['participant_id']}#privacy"
        page = client.get(result.headers['location'])
        assert 'requires controller review before deletion can complete' in page.text
        assert 'were deleted' not in page.text

    with SessionLocal() as db:
        participant_row = db.get(Participant, context['participant_id'])
        assert participant_row is not None
        request_row = db.scalar(select(ParticipantPrivacyRequest).where(
            ParticipantPrivacyRequest.organisation_id == context['organisation_id'],
            ParticipantPrivacyRequest.participant_id == context['participant_id'],
            ParticipantPrivacyRequest.request_type == 'deletion',
        ))
        assert request_row is not None
        assert request_row.status == 'requires_controller_review'
        governance = db.scalar(select(StudyGovernance).where(StudyGovernance.study_id == context['study_id']))
        assert governance is not None
        governance.deletion_retention_exception = original_exception
        db.commit()


def test_researcher_privacy_delete_storage_failure_is_not_reported_as_success(monkeypatch):
    from app.models import ActivityResponse, EvidenceFile, Participant, ParticipantPrivacyRequest
    import app.main as main_module

    context = _prepare_participant_api_activity_response_context('researcher-privacy-storage-failure')
    with SessionLocal() as db:
        response_row = ActivityResponse(
            organisation_id=context['organisation_id'], study_id=context['study_id'],
            activity_id=context['activity_id'], participant_id=context['participant_id'], value_json='{}',
        )
        db.add(response_row)
        db.flush()
        db.add(EvidenceFile(
            organisation_id=context['organisation_id'], study_id=context['study_id'],
            activity_id=context['activity_id'], participant_id=context['participant_id'],
            response_id=response_row.id, original_name='retry.txt',
            stored_name='synthetic-researcher-retry.txt', content_type='text/plain',
        ))
        db.commit()

    def unavailable(_key):
        raise RuntimeError('storage unavailable')

    monkeypatch.setattr(main_module.storage, 'delete', unavailable)
    with client:
        client.cookies.clear()
        assert auth().status_code == 303
        assert post_with_csrf(
            f"/participants/{context['participant_id']}/privacy/delete-request",
            follow_redirects=False,
        ).status_code == 303
        detail = client.get(f"/participants/{context['participant_id']}")
        token_match = re.search(r'name="workflow_token" value="([^"]+)"', detail.text)
        assert token_match is not None
        result = post_with_csrf(
            f"/participants/{context['participant_id']}/privacy/delete-execute",
            data={'workflow_token': token_match.group(1), 'mode': 'delete'},
            follow_redirects=False,
        )
        assert result.status_code == 303
        assert result.headers['location'] == f"/participants/{context['participant_id']}#privacy"
        page = client.get(result.headers['location'])
        assert 'Deletion is being safely retried and is not yet complete' in page.text
        assert 'were deleted' not in page.text

    with SessionLocal() as db:
        assert db.get(Participant, context['participant_id']) is not None
        request_row = db.scalar(select(ParticipantPrivacyRequest).where(
            ParticipantPrivacyRequest.organisation_id == context['organisation_id'],
            ParticipantPrivacyRequest.participant_id == context['participant_id'],
            ParticipantPrivacyRequest.request_type == 'deletion',
        ))
        assert request_row is not None
        assert request_row.status == 'failed_retrying'
        assert request_row.retriable is True


@pytest.mark.parametrize('missing_all', [False, True])
def test_researcher_privacy_delete_completes_when_azure_evidence_blob_is_already_missing(monkeypatch, missing_all):
    from azure.core.exceptions import ResourceNotFoundError
    from app.models import (
        ActivityResponse,
        EvidenceFile,
        Participant,
        ParticipantPasswordCredential,
        ParticipantPrivacyRequest,
    )
    from app.security import hash_password
    from app.storage import AzureBlobStorage
    import app.main as main_module

    context = _prepare_participant_api_activity_response_context(
        'researcher-privacy-missing-azure-blob-all'
        if missing_all
        else 'researcher-privacy-missing-azure-blob-one'
    )
    existing_key = 'synthetic-existing-azure-evidence.txt'
    missing_key = 'synthetic-missing-azure-evidence.txt'
    with SessionLocal() as db:
        response_row = ActivityResponse(
            organisation_id=context['organisation_id'], study_id=context['study_id'],
            activity_id=context['activity_id'], participant_id=context['participant_id'], value_json='{}',
        )
        db.add(response_row)
        db.flush()
        for stored_name in (existing_key, missing_key):
            db.add(EvidenceFile(
                organisation_id=context['organisation_id'], study_id=context['study_id'],
                activity_id=context['activity_id'], participant_id=context['participant_id'],
                response_id=response_row.id, original_name='evidence.txt', stored_name=stored_name,
                content_type='text/plain',
            ))
        credential = ParticipantPasswordCredential(
            organisation_id=context['organisation_id'],
            participant_id=context['participant_id'],
            participant_invitation_id=context['invitation_id'],
            login_identifier_normalised=unique_value('deletion-credential').lower(),
            password_hash=hash_password('Synthetic-test-password-123!'),
        )
        db.add(credential)
        db.commit()
        credential_id = credential.id

    class SyntheticAzureContainer:
        def __init__(self):
            self.deleted = []

        def delete_blob(self, key, *, delete_snapshots):
            self.deleted.append((key, delete_snapshots))
            if missing_all or key == missing_key:
                error = ResourceNotFoundError(message='synthetic absent blob')
                error.error_code = 'BlobNotFound'
                raise error

    container = SyntheticAzureContainer()
    azure_storage = object.__new__(AzureBlobStorage)
    azure_storage.container = container
    monkeypatch.setattr(main_module, 'storage', azure_storage)
    with client:
        client.cookies.clear()
        assert auth().status_code == 303
        assert post_with_csrf(
            f"/participants/{context['participant_id']}/privacy/delete-request",
            follow_redirects=False,
        ).status_code == 303
        detail = client.get(f"/participants/{context['participant_id']}")
        token_match = re.search(r'name="workflow_token" value="([^"]+)"', detail.text)
        assert token_match is not None
        result = post_with_csrf(
            f"/participants/{context['participant_id']}/privacy/delete-execute",
            data={'workflow_token': token_match.group(1), 'mode': 'delete'},
            follow_redirects=False,
        )
        assert result.status_code == 303
        assert result.headers['location'] == '/participants'

    assert {key for key, snapshots in container.deleted if snapshots == 'include'} == {
        existing_key,
        missing_key,
    }
    with SessionLocal() as db:
        assert db.get(Participant, context['participant_id']) is None
        assert db.scalar(select(EvidenceFile).where(EvidenceFile.participant_id == context['participant_id'])) is None
        assert db.get(ParticipantPasswordCredential, credential_id) is None
        request_row = db.scalar(select(ParticipantPrivacyRequest).where(
            ParticipantPrivacyRequest.organisation_id == context['organisation_id'],
            ParticipantPrivacyRequest.request_type == 'deletion',
            ParticipantPrivacyRequest.scope == 'account',
        ).order_by(ParticipantPrivacyRequest.id.desc()))
        assert request_row is not None
        assert request_row.status == 'completed'
        assert request_row.retriable is False
        assert request_row.last_error_code == ''


def test_privacy_retention_apply_processes_configured_participants_and_audits():
    from app.models import AuditEvent, Participant
    original_days = settings.privacy_retention_days
    original_statuses = settings.privacy_retention_statuses
    original_action = settings.privacy_retention_action
    try:
        settings.privacy_retention_days = 1
        settings.privacy_retention_statuses = 'withdrawn'
        settings.privacy_retention_action = 'anonymise'

        with client:
            client.cookies.clear()
            auth()
            created = post_with_csrf(
                '/participants',
                data={
                    'reference': 'PRIV-RET-1',
                    'name': 'Retention Candidate',
                    'email': 'retention.candidate@example.org',
                    'phone': '',
                    'status_value': 'withdrawn',
                    'consent_status': 'withdrawn',
                    'communication_preference': 'email',
                    'tags': '',
                    'notes': '',
                },
                follow_redirects=False,
            )
            participant_id = int(created.headers['location'].rsplit('/', 1)[-1])

            with SessionLocal() as db:
                row = db.get(Participant, participant_id)
                row.created_at = now() - timedelta(days=30)
                db.commit()

            apply_result = post_with_csrf('/privacy/retention/apply', follow_redirects=False)
            assert apply_result.status_code == 303

            with SessionLocal() as db:
                refreshed = db.get(Participant, participant_id)
                assert refreshed is not None
                assert refreshed.name.startswith('Anonymised Participant')
                summary = db.scalar(
                    select(AuditEvent)
                    .where(AuditEvent.action == 'privacy.retention_applied')
                    .order_by(AuditEvent.id.desc())
                )
                assert summary is not None
                assert '"processed":' in summary.detail
    finally:
        settings.privacy_retention_days = original_days
        settings.privacy_retention_statuses = original_statuses
        settings.privacy_retention_action = original_action


def test_privacy_retention_cannot_run_without_a_controller_approved_period():
    original_days = settings.privacy_retention_days
    try:
        settings.privacy_retention_days = None
        with client:
            auth()
            response = post_with_csrf('/privacy/retention/apply', follow_redirects=False)
            assert response.status_code == 400
            assert 'controller-approved retention period' in response.text
    finally:
        settings.privacy_retention_days = original_days


def test_study_and_project_edit_forms_render():
    with client:
        auth()
        projects=client.get('/projects')
        project_id=int(projects.text.split('/projects/')[1].split('"')[0])
        detail=client.get(f'/projects/{project_id}')
        assert '/edit' in detail.text and 'Edit project' in detail.text
        studies=client.get('/studies')
        study_id=int(studies.text.split('/studies/')[1].split('"')[0])
        study=client.get(f'/studies/{study_id}')
        assert 'Edit study settings' in study.text and 'Activity builder' in study.text


def test_enterprise_security_headers_and_access_interface():
    with client:
        auth()
        page = client.get('/studies')
        assert page.headers['x-content-type-options'] == 'nosniff'
        assert page.headers['x-frame-options'] == 'DENY'
        assert "frame-ancestors 'none'" in page.headers['content-security-policy']
        csp = page.headers['content-security-policy']
        assert "script-src 'self' 'nonce-" in csp
        assert "'unsafe-inline'" not in csp
        study_id = int(page.text.split('/studies/')[1].split('"')[0])
        detail = client.get(f'/studies/{study_id}')
        assert 'Study access' in detail.text
        assert 'Skip to main content' in detail.text


def test_research_evidence_explorer_api_and_ui_enforce_study_scope(monkeypatch):
    from app.models import (
        Activity,
        ActivityResponse,
        Participant,
        ResearchAnalysisSuggestion,
        Study,
        User,
    )

    monkeypatch.setattr(settings, 'research_intelligence_enabled', True)
    with client:
        auth()
        with SessionLocal() as db:
            study = db.scalar(select(Study).order_by(Study.id))
            activity = db.scalar(select(Activity).where(Activity.study_id == study.id).order_by(Activity.id))
            owner = db.scalar(select(User).where(User.organisation_id == study.organisation_id).order_by(User.id))
            participant = Participant(
                organisation_id=study.organisation_id,
                reference=unique_value('explorer'),
                name='Evidence Explorer Participant',
                created_by_id=owner.id,
            )
            db.add(participant)
            db.flush()
            response = ActivityResponse(
                organisation_id=study.organisation_id,
                study_id=study.id,
                activity_id=activity.id,
                participant_id=participant.id,
                value_json='{"text":"The library opening hours make evening visits difficult."}',
                status='submitted',
            )
            db.add(response); db.flush()
            db.add(ResearchAnalysisSuggestion(
                organisation_id=study.organisation_id,
                study_id=study.id,
                source_response_id=response.id,
                source_snapshot='The library opening hours make evening visits difficult.',
                suggested_codes_json='[{"label":"opening hours","evidence":"opening hours"}]',
                provisional_insight='Evening access may need further review.',
                status='awaiting_researcher_review',
            ))
            other_study = Study(
                organisation_id=study.organisation_id,
                project_id=study.project_id,
                title='Out of scope evidence study',
                code=unique_value('scope').upper(),
                created_by_id=study.created_by_id,
            )
            db.add(other_study)
            db.flush()
            other_activity = Activity(
                organisation_id=study.organisation_id,
                study_id=other_study.id,
                title='Other study diary',
            )
            db.add(other_activity)
            db.flush()
            other_response = ActivityResponse(
                organisation_id=study.organisation_id,
                study_id=other_study.id,
                activity_id=other_activity.id,
                participant_id=participant.id,
                value_json='{"text":"The library opening hours are unrelated to this study."}',
                status='submitted',
            )
            db.add(other_response)
            db.commit()
            study_id, response_id, other_response_id = study.id, response.id, other_response.id

        response = client.get(f'/api/v1/research/studies/{study_id}/evidence?code=opening%20hours')
        assert response.status_code == 200
        payload = response.json()
        item = next(item for item in payload['data'] if item['response_id'] == response_id)
        assert item['source_excerpt'] == 'The library opening hours make evening visits difficult.'
        assert item['analysis_status'] == 'awaiting_researcher_review'
        assert item['source_type'] == 'activity_response'
        assert other_response_id not in {item['response_id'] for item in payload['data']}

        quotes = client.get(f'/api/v1/research/studies/{study_id}/quotes?q=evening')
        assert quotes.status_code == 200
        assert any(item['response_id'] == response_id for item in quotes.json()['data'])
        page = client.get(f'/studies/{study_id}/evidence-explorer?q=library')
        assert page.status_code == 200
        assert 'Evidence Explorer' in page.text
        assert 'library opening hours' in page.text

        assert client.get('/api/v1/research/studies/999999/evidence').status_code == 404


def test_theme_explorer_requires_accepted_analysis_and_preserves_source_links(monkeypatch):
    from app.models import Activity, ActivityResponse, Participant, ResearchAnalysisSuggestion, Study, User

    monkeypatch.setattr(settings, 'research_intelligence_enabled', True)
    with client:
        auth()
        with SessionLocal() as db:
            study = db.scalar(select(Study).order_by(Study.id))
            source = db.scalar(
                select(ResearchAnalysisSuggestion).where(
                    ResearchAnalysisSuggestion.organisation_id == study.organisation_id,
                    ResearchAnalysisSuggestion.study_id == study.id,
                ).order_by(ResearchAnalysisSuggestion.id)
            )
            if not source:
                response = db.scalar(
                    select(ActivityResponse).where(
                        ActivityResponse.organisation_id == study.organisation_id,
                        ActivityResponse.study_id == study.id,
                    ).order_by(ActivityResponse.id)
                )
                if not response:
                    owner = db.scalar(select(User).where(User.organisation_id == study.organisation_id).order_by(User.id))
                    participant = Participant(
                        organisation_id=study.organisation_id,
                        reference=unique_value('theme'),
                        name='Theme Explorer Participant',
                        created_by_id=owner.id,
                    )
                    activity = Activity(
                        organisation_id=study.organisation_id,
                        study_id=study.id,
                        title='Theme explorer source',
                    )
                    db.add_all([participant, activity])
                    db.flush()
                    response = ActivityResponse(
                        organisation_id=study.organisation_id,
                        study_id=study.id,
                        activity_id=activity.id,
                        participant_id=participant.id,
                        value_json='{"text":"A source account for researcher-created themes."}',
                        status='submitted',
                    )
                    db.add(response)
                    db.flush()
                source = ResearchAnalysisSuggestion(
                    organisation_id=study.organisation_id,
                    study_id=study.id,
                    source_response_id=response.id,
                    source_snapshot='Seeded source snapshot',
                    suggested_codes_json='[]',
                    provisional_insight='Reviewed source analysis',
                    status='accepted',
                )
                db.add(source)
            source.status = 'accepted'
            db.commit()
            study_id, suggestion_id, response_id = study.id, source.id, source.source_response_id

        created = post_with_csrf(
            f'/studies/{study_id}/themes',
            data={
                'name': 'Access barriers',
                'description': 'A researcher-created working theme.',
                'source_suggestion_ids': str(suggestion_id),
            },
            follow_redirects=False,
        )
        assert created.status_code == 303
        payload = client.get(f'/api/v1/research/studies/{study_id}/themes').json()
        theme = next(item for item in payload['data'] if item['name'] == 'Access barriers')
        assert theme['status'] == 'researcher_draft'
        assert theme['source_suggestion_ids'] == [suggestion_id]
        assert theme['source_response_ids'] == [response_id]
        page = client.get(f'/studies/{study_id}/theme-explorer')
        assert page.status_code == 200
        assert 'Theme Explorer' in page.text


def test_csp_nonce_is_present_on_public_and_authenticated_pages():
    with client:
        public_page = client.get('/login')
        public_csp = public_page.headers['content-security-policy']
        assert "script-src 'self' 'nonce-" in public_csp
        assert 'nonce="' in public_page.text

        auth()
        private_page = client.get('/projects')
        private_csp = private_page.headers['content-security-policy']
        assert "script-src 'self' 'nonce-" in private_csp
        assert 'nonce="' in private_page.text


def test_researcher_theme_development_links_codes_and_reconstructs_supporting_extracts(monkeypatch):
    from app.models import ActivityResponse, AnalysisTarget, CodeApplication, ResearchCode, ResearchTheme
    from app.passage_coding import text_anchor

    monkeypatch.setattr(settings, 'research_intelligence_enabled', True)
    with client:
        client.cookies.clear(); auth()
        study_id = int(client.get('/studies').text.split('/studies/')[1].split('"')[0])
        code_name = unique_value('Theme support code')
        theme_name = unique_value('Community access theme')
        assert post_with_csrf(f'/studies/{study_id}/codebook', data={'name': code_name, 'definition': 'Supporting material', 'parent_code_id': ''}, follow_redirects=False).status_code == 303
        assert post_with_csrf(f'/studies/{study_id}/themes', data={'name': theme_name, 'description': 'Initial researcher definition', 'source_suggestion_ids': ''}, follow_redirects=False).status_code == 303
        with SessionLocal() as db:
            code = db.scalar(select(ResearchCode).where(ResearchCode.study_id == study_id, ResearchCode.name == code_name))
            theme = db.scalar(select(ResearchTheme).where(ResearchTheme.study_id == study_id, ResearchTheme.name == theme_name))
            response = db.scalar(select(ActivityResponse).where(ActivityResponse.study_id == study_id).order_by(ActivityResponse.id))
            owner = db.scalar(select(User).where(User.organisation_id == theme.organisation_id).order_by(User.id))
            response.value_json = json.dumps({'text': '<Shared 😀 place> makes access easier.'})
            target = AnalysisTarget(organisation_id=theme.organisation_id, study_id=study_id, target_type='activity_response', activity_response_id=response.id, anchor_json='{}', authorship='researcher', created_by_id=owner.id)
            db.add(target); db.flush()
            db.add(CodeApplication(organisation_id=theme.organisation_id, study_id=study_id, analysis_target_id=target.id, research_code_id=code.id, applied_by_id=owner.id, anchor_json=text_anchor('<Shared 😀 place> makes access easier.', 0, 16)))
            db.commit(); code_id, theme_id = code.id, theme.id
        assert post_with_csrf(f'/studies/{study_id}/themes/{theme_id}/codes', data={'research_code_id': str(code_id)}, follow_redirects=False).status_code == 303
        page = client.get(f'/studies/{study_id}/theme-explorer')
        assert theme_name in page.text and code_name in page.text
        assert '&lt;Shared 😀 place&gt;' in page.text and '<Shared 😀 place>' not in page.text
        assert 'Supporting coded extracts' in page.text and 'created by' in page.text
        assert post_with_csrf(f'/studies/{study_id}/themes/{theme_id}/edit', data={'name': theme_name, 'description': 'Refined researcher definition'}, follow_redirects=False).status_code == 303
        assert post_with_csrf(f'/studies/{study_id}/themes/{theme_id}/archive', follow_redirects=False).status_code == 303
        assert 'Archived' in client.get(f'/studies/{study_id}/theme-explorer').text
        assert post_with_csrf(f'/studies/{study_id}/themes/{theme_id}/restore', follow_redirects=False).status_code == 303


def test_case_matrix_derives_code_and_theme_cells_with_traceable_escaped_excerpts():
    from app.models import Activity, ActivityResponse, AnalysisTarget, CodeApplication, Participant, ResearchCode, ResearchTheme, ResearchThemeCode, Study, StudyEnrolment
    from app.passage_coding import text_anchor

    with client:
        client.cookies.clear(); auth()
        with SessionLocal() as db:
            study = db.scalar(select(Study).order_by(Study.id))
            owner = db.scalar(select(User).where(User.organisation_id == study.organisation_id).order_by(User.id))
            response = db.scalar(select(ActivityResponse).where(ActivityResponse.study_id == study.id).order_by(ActivityResponse.id))
            body = '<Matrix 😀 excerpt> supports comparison.'
            if response is None:
                participant = Participant(organisation_id=study.organisation_id, reference=unique_value('matrix-case'), name='Matrix participant', created_by_id=owner.id)
                activity = Activity(organisation_id=study.organisation_id, study_id=study.id, title='Matrix source')
                db.add_all([participant, activity]); db.flush()
                db.add(StudyEnrolment(organisation_id=study.organisation_id, study_id=study.id, participant_id=participant.id, status='enrolled'))
                response = ActivityResponse(organisation_id=study.organisation_id, study_id=study.id, activity_id=activity.id, participant_id=participant.id, value_json=json.dumps({'text': body}), status='submitted')
                db.add(response)
            else:
                response.value_json = json.dumps({'text': body})
            db.flush()
            code = ResearchCode(organisation_id=study.organisation_id, study_id=study.id, name=unique_value('Matrix code'), definition='Matrix dimension', created_by_id=owner.id)
            theme = ResearchTheme(organisation_id=study.organisation_id, study_id=study.id, name=unique_value('Matrix theme'), description='Researcher theme', source_suggestion_ids_json='[]', status='researcher_draft', created_by_id=owner.id)
            target = AnalysisTarget(organisation_id=study.organisation_id, study_id=study.id, target_type='activity_response', activity_response_id=response.id, anchor_json='{}', authorship='researcher', created_by_id=owner.id)
            db.add_all([code, theme, target]); db.flush()
            db.add_all([
                CodeApplication(organisation_id=study.organisation_id, study_id=study.id, analysis_target_id=target.id, research_code_id=code.id, applied_by_id=owner.id, anchor_json=text_anchor(body, 0, 18)),
                ResearchThemeCode(organisation_id=study.organisation_id, study_id=study.id, research_theme_id=theme.id, research_code_id=code.id, linked_by_id=owner.id),
            ])
            db.commit(); project_id, study_id, code_id, theme_id, target_id = study.project_id, study.id, code.id, theme.id, target.id
        code_page = client.get(f'/projects/{project_id}/workspace/matrices?study_id={study_id}&dimension=code&column_id={code_id}')
        assert code_page.status_code == 200 and 'Participant / case matrix' in code_page.text
        assert '&lt;Matrix 😀 excerpt&gt;' in code_page.text and '<Matrix 😀 excerpt>' not in code_page.text
        assert 'Open source entry' in code_page.text and 'not prevalence claims' in code_page.text
        theme_page = client.get(f'/projects/{project_id}/workspace/matrices?study_id={study_id}&dimension=theme&column_id={theme_id}')
        assert theme_page.status_code == 200 and 'Matrix theme' in theme_page.text and 'Matrix code' in theme_page.text
        assert client.get(f'/projects/{project_id}/workspace/matrices?study_id={study_id}&dimension=theme&column_id=999999').status_code == 404
        with SessionLocal() as db:
            application = db.scalar(select(CodeApplication).where(CodeApplication.analysis_target_id == target_id))
            db.delete(application); db.flush(); db.delete(db.get(AnalysisTarget, target_id)); db.commit()


def test_longitudinal_analysis_orders_source_time_and_filters_participant_theme_and_context():
    from app.models import Activity, ActivityResponse, AnalysisTarget, CodeApplication, Participant, ResearchCode, ResearchTheme, ResearchThemeCode, Study, StudyEnrolment
    from app.passage_coding import text_anchor

    with client:
        client.cookies.clear(); auth()
        with SessionLocal() as db:
            study = db.scalar(select(Study).order_by(Study.id))
            owner = db.scalar(select(User).where(User.organisation_id == study.organisation_id).order_by(User.id))
            participant = Participant(organisation_id=study.organisation_id, reference=unique_value('timeline-case'), name='Timeline participant', created_by_id=owner.id)
            activity = Activity(organisation_id=study.organisation_id, study_id=study.id, title='Repeated diary', allow_multiple_entries=True)
            code = ResearchCode(organisation_id=study.organisation_id, study_id=study.id, name=unique_value('Change code'), definition='Change over time', created_by_id=owner.id)
            theme = ResearchTheme(organisation_id=study.organisation_id, study_id=study.id, name=unique_value('Change theme'), description='Researcher interpretation', source_suggestion_ids_json='[]', status='researcher_draft', created_by_id=owner.id)
            db.add_all([participant, activity, code, theme]); db.flush()
            db.add_all([
                StudyEnrolment(organisation_id=study.organisation_id, study_id=study.id, participant_id=participant.id, status='enrolled'),
                ResearchThemeCode(organisation_id=study.organisation_id, study_id=study.id, research_theme_id=theme.id, research_code_id=code.id, linked_by_id=owner.id),
            ])
            bodies = ['<Earlier 😀 account>', '<Later 😀 account>']
            dates = [datetime(2026, 1, 5, 9, tzinfo=timezone.utc), datetime(2026, 2, 7, 10, tzinfo=timezone.utc)]
            targets = []
            for index, body in enumerate(bodies):
                response = ActivityResponse(organisation_id=study.organisation_id, study_id=study.id, activity_id=activity.id, participant_id=participant.id, value_json=json.dumps({'text': body, 'place': 'Town centre', 'trajectory_stage': 'early' if index == 0 else 'later'}), status='submitted', repeatable=True, submitted_at=dates[index])
                db.add(response); db.flush()
                target = AnalysisTarget(organisation_id=study.organisation_id, study_id=study.id, target_type='activity_response', activity_response_id=response.id, anchor_json='{}', authorship='researcher', created_by_id=owner.id)
                db.add(target); db.flush(); targets.append(target.id)
                db.add(CodeApplication(organisation_id=study.organisation_id, study_id=study.id, analysis_target_id=target.id, research_code_id=code.id, applied_by_id=owner.id, anchor_json=text_anchor(body, 0, len(body)), created_at=dates[index] + timedelta(days=2)))
            db.commit(); project_id, study_id, participant_id, code_id, theme_id = study.project_id, study.id, participant.id, code.id, theme.id
        code_page = client.get(f'/projects/{project_id}/workspace/longitudinal?study_id={study_id}&participant_id={participant_id}&dimension=code&column_id={code_id}&context_key=place&context_value=Town')
        assert code_page.status_code == 200 and 'Chronology is not causation' in code_page.text
        assert code_page.text.index('&lt;Earlier 😀 account&gt;') < code_page.text.index('&lt;Later 😀 account&gt;')
        assert 'Submitted 05 Jan 2026' in code_page.text and 'Coding applied 07 Jan 2026' in code_page.text
        assert 'Trajectory Stage:' in code_page.text and 'Open original entry and context' in code_page.text
        theme_page = client.get(f'/projects/{project_id}/workspace/longitudinal?study_id={study_id}&participant_id={participant_id}&dimension=theme&column_id={theme_id}')
        assert theme_page.status_code == 200 and 'Change theme' in theme_page.text and 'Change code' in theme_page.text
        assert client.get(f'/projects/{project_id}/workspace/longitudinal?study_id={study_id}&dimension=theme&column_id=999999').status_code == 404
        with SessionLocal() as db:
            for target_id in targets:
                application = db.scalar(select(CodeApplication).where(CodeApplication.analysis_target_id == target_id))
                db.delete(application); db.flush(); db.delete(db.get(AnalysisTarget, target_id))
            db.commit()


def test_templates_do_not_use_inline_scripts_or_inline_event_handlers():
    for file_path in glob('app/templates/**/*.html', recursive=True):
        html = Path(file_path).read_text(encoding='utf-8')
        assert 'onclick=' not in html
        assert 'onchange=' not in html
        assert 'oninput=' not in html
        assert re.search(r'<script(?![^>]*\bsrc=)[^>]*>', html, flags=re.IGNORECASE) is None


def test_study_access_assignment():
    from app.db import SessionLocal
    from app.models import OrganisationMembership, User, Study, StudyAccess
    from app.security import hash_password
    from sqlalchemy import select
    with client:
        auth()
        with SessionLocal() as db:
            owner = db.scalar(select(User).where(User.email == 'admin@politis.local'))
            researcher = db.scalar(select(User).where(User.email == 'permissions@example.org'))
            if not researcher:
                researcher = User(organisation_id=owner.organisation_id, name='Permissions Researcher', email='permissions@example.org', password_hash=hash_password('SecurePass123!'), role='researcher')
                db.add(researcher); db.flush()
                db.add(OrganisationMembership(user_id=researcher.id, organisation_id=owner.organisation_id, role='researcher'))
                db.commit(); db.refresh(researcher)
            study = db.scalar(select(Study).where(Study.organisation_id == owner.organisation_id).order_by(Study.id))
            researcher_id, study_id = researcher.id, study.id
        response = post_with_csrf(f'/studies/{study_id}/access', data={'user_id': researcher_id, 'permission': 'view'}, follow_redirects=False)
        assert response.status_code == 303
        with SessionLocal() as db:
            row = db.scalar(select(StudyAccess).where(StudyAccess.study_id == study_id, StudyAccess.user_id == researcher_id))
            assert row and row.permission == 'view'


def test_storage_limit_and_antivirus_test_signature(tmp_path):
    from io import BytesIO
    from app.storage import LocalStorage
    from app.scanner import scan_file
    local = LocalStorage(tmp_path)
    stored = local.save_stream(BytesIO(b'normal evidence'), 'note.txt', 100)
    assert stored.size == 15 and len(stored.sha256_hex) == 64
    infected = local.save_stream(BytesIO(b'EICAR-STANDARD-ANTIVIRUS-TEST-FILE'), 'test.txt', 100)
    status, _ = scan_file(local.path(infected.key))
    assert status == 'infected'
    try:
        local.save_stream(BytesIO(b'x' * 101), 'large.txt', 100)
        assert False, 'Expected upload limit rejection'
    except ValueError:
        pass


def test_local_storage_delete_is_idempotent_for_an_already_missing_object(tmp_path):
    from app.storage import LocalStorage

    LocalStorage(tmp_path).delete('already-missing.txt')


def test_azure_blob_storage_delete_treats_only_blob_not_found_as_success():
    from azure.core.exceptions import ResourceNotFoundError
    from app.storage import AzureBlobStorage

    class SyntheticContainer:
        def __init__(self):
            self.calls = []

        def delete_blob(self, key, *, delete_snapshots):
            self.calls.append((key, delete_snapshots))
            error = ResourceNotFoundError(message='synthetic absent blob')
            error.error_code = 'BlobNotFound'
            raise error

    container = SyntheticContainer()
    storage = object.__new__(AzureBlobStorage)
    storage.container = container

    storage.delete('evidence/already-missing.txt')

    assert container.calls == [('evidence/already-missing.txt', 'include')]


@pytest.mark.parametrize('error_factory', [
    lambda: _azure_resource_not_found('ContainerNotFound'),
    lambda: _azure_storage_error('ClientAuthenticationError'),
    lambda: _azure_storage_error('HttpResponseError'),
    lambda: _azure_storage_error('ServiceRequestError'),
    lambda: _azure_storage_error('ServiceResponseError'),
    lambda: RuntimeError('synthetic unexpected failure'),
])
def test_azure_blob_storage_delete_propagates_non_blob_not_found_failures(error_factory):
    from app.storage import AzureBlobStorage

    error = error_factory()

    class SyntheticContainer:
        def delete_blob(self, _key, *, delete_snapshots):
            assert delete_snapshots == 'include'
            raise error

    storage = object.__new__(AzureBlobStorage)
    storage.container = SyntheticContainer()

    with pytest.raises(type(error)):
        storage.delete('evidence/not-safe-to-ignore.txt')


def _azure_resource_not_found(error_code):
    from azure.core.exceptions import ResourceNotFoundError

    error = ResourceNotFoundError(message='synthetic storage response')
    error.error_code = error_code
    return error


def _azure_storage_error(name):
    from azure.core.exceptions import (
        ClientAuthenticationError,
        HttpResponseError,
        ServiceRequestError,
        ServiceResponseError,
    )

    errors = {
        'ClientAuthenticationError': ClientAuthenticationError,
        'HttpResponseError': HttpResponseError,
        'ServiceRequestError': ServiceRequestError,
        'ServiceResponseError': ServiceResponseError,
    }
    return errors[name](message='synthetic storage failure')


def test_defender_webhook_validation_and_unknown_result():
    with client:
        validation = client.post('/webhooks/defender-storage', json=[{
            'eventType': 'Microsoft.EventGrid.SubscriptionValidationEvent',
            'data': {'validationCode': 'abc123'}
        }])
        assert validation.status_code == 200
        assert validation.json()['validationResponse'] == 'abc123'
        result = client.post('/webhooks/defender-storage', json=[{
            'eventType': 'Microsoft.Security.MalwareScanningResult',
            'data': {'blobUri': 'https://example.blob.core.windows.net/evidence/missing.pdf', 'scanResultType': 'No threats found'}
        }])
        assert result.status_code == 200 and result.json()['accepted'] is True


def test_hosted_webhook_rejects_unsigned_and_invalid_requests_and_logs(caplog):
    from app.config import settings
    original_env = settings.environment
    original_secret = settings.azure_defender_webhook_secret
    settings.environment = 'production'
    settings.azure_defender_webhook_secret = 'webhook-signature-secret'
    caplog.set_level('WARNING', logger='pcip.security')
    try:
        unsigned = client.post('/webhooks/defender-storage', json=[{'eventType': 'Microsoft.EventGrid.SubscriptionValidationEvent', 'data': {'validationCode': 'abc'}}])
        assert unsigned.status_code == 401
        assert 'Missing webhook signature.' in unsigned.text

        invalid = client.post('/webhooks/defender-storage', headers={'x-pcip-webhook-secret': 'wrong'}, json=[{'eventType': 'Microsoft.EventGrid.SubscriptionValidationEvent', 'data': {'validationCode': 'abc'}}])
        assert invalid.status_code == 401
        assert 'Invalid webhook secret.' in invalid.text

        messages = [r.message for r in caplog.records if 'webhook_rejected' in r.message]
        assert any('reason=unsigned' in m for m in messages)
        assert any('reason=invalid_signature' in m for m in messages)
    finally:
        settings.environment = original_env
        settings.azure_defender_webhook_secret = original_secret


def create_evidence_with_status(scan_status: str) -> int:
    from app.models import Activity, EvidenceFile, Participant, Study, User
    with SessionLocal() as db:
        owner = db.scalar(select(User).where(User.email == 'admin@politis.local'))
        study = db.scalar(select(Study).where(Study.organisation_id == owner.organisation_id).order_by(Study.id.asc()))
        activity = db.scalar(select(Activity).where(Activity.study_id == study.id).order_by(Activity.id.asc()))
        participant = Participant(
            organisation_id=owner.organisation_id,
            reference=unique_value('EVP').upper(),
            name='Evidence Participant',
            email=None,
            phone=None,
            status='prospective',
            consent_status='pending',
            communication_preference='email',
            tags='',
            demographics_json='{}',
            notes='',
            created_by_id=owner.id,
        )
        db.add(participant)
        db.flush()
        row = EvidenceFile(
            organisation_id=owner.organisation_id,
            study_id=study.id,
            activity_id=activity.id,
            participant_id=participant.id,
            response_id=None,
            original_name='blocked.txt',
            stored_name=f"{unique_value('missing-file')}.txt",
            content_type='text/plain',
            size_bytes=1,
            sha256_hex='0' * 64,
            scan_status=scan_status,
            scan_detail='',
            storage_provider='local',
            blob_uri='',
        )
        db.add(row)
        db.commit()
        db.refresh(row)
        return row.id


def test_participant_detail_surfaces_evidence_file_and_scan_status():
    from app.models import EvidenceFile

    with client:
        client.cookies.clear()
        auth()
        evidence_id = create_evidence_with_status('pending')
        with SessionLocal() as db:
            evidence = db.get(EvidenceFile, evidence_id)
            participant_id = evidence.participant_id

        response = client.get(f'/participants/{participant_id}')

        assert response.status_code == 200
        assert 'Evidence files' in response.text
        assert 'blocked.txt' in response.text
        assert 'Pending' in response.text
        assert f'/evidence/{evidence_id}' in response.text


@pytest.mark.parametrize('scan_status', ['not_scanned', 'pending', 'failed', 'not_configured', 'error'])
def test_evidence_download_blocks_non_clean_scan_states(scan_status):
    with client:
        client.cookies.clear()
        auth()
        evidence_id = create_evidence_with_status(scan_status)
        response = client.get(f'/evidence/{evidence_id}')
        assert response.status_code == 423
        assert 'explicitly CLEAN' in response.text


def test_evidence_download_allows_dev_bypass_only_when_explicitly_enabled():
    from app.config import settings
    original_env = settings.environment
    original_bypass = settings.development_allow_unscanned_downloads
    try:
        settings.environment = 'development'
        settings.development_allow_unscanned_downloads = False
        with client:
            client.cookies.clear()
            auth()
            blocked_id = create_evidence_with_status('pending')
            blocked = client.get(f'/evidence/{blocked_id}')
            assert blocked.status_code == 423

        settings.development_allow_unscanned_downloads = True
        with client:
            client.cookies.clear()
            auth()
            bypass_id = create_evidence_with_status('pending')
            bypass = client.get(f'/evidence/{bypass_id}')
            # Bypass allows the request to pass the scan gate; file is still absent in local storage.
            assert bypass.status_code == 404
    finally:
        settings.environment = original_env
        settings.development_allow_unscanned_downloads = original_bypass


def test_azure_configuration_is_present():
    from app.config import settings
    assert settings.storage_backend == 'local'
    assert settings.azure_storage_container == 'evidence'
    assert settings.defender_require_clean_download is True


def test_login_page_respects_sign_in_configuration():
    from app.config import settings
    original_entra = settings.entra_enabled
    original_local = settings.local_login_enabled
    try:
        settings.entra_enabled = False
        settings.local_login_enabled = True
        response = client.get('/login')
        assert response.status_code == 200
        assert 'Sign in with Microsoft' not in response.text
        assert 'Forgot your password?' in response.text
    finally:
        settings.entra_enabled = original_entra
        settings.local_login_enabled = original_local

def test_user_model_supports_external_identity():
    from app.models import User
    columns = User.__table__.columns
    assert 'external_provider' in columns
    assert 'external_subject' in columns
    assert 'last_login_at' in columns

def test_failed_logins_lock_account():
    with SessionLocal() as db:
        before_user = db.scalar(
            select(User).where(User.email == "admin@politis.local")
        )
        assert before_user is not None
        before_session_version = before_user.session_version

    with client:
        for _ in range(settings.login_max_failed_attempts):
            response = post_with_csrf(
                "/login",
                data={
                    "email": "admin@politis.local",
                    "password": "wrong-password",
                },
                follow_redirects=False,
            )
            assert response.status_code == 200
            assert "Email or password is incorrect." in response.text

        response = login()
        assert response.status_code == 200
        assert "Email or password is incorrect." in response.text

        with SessionLocal() as db:
            user = db.scalar(
                select(User).where(User.email == "admin@politis.local")
            )
            assert user is not None
            assert user.failed_login_count == settings.login_max_failed_attempts
            assert user.locked_until is not None
            assert user.session_version == before_session_version + 1


def test_expired_lockout_allows_login_and_resets_counter():
    with SessionLocal() as db:
        user = db.scalar(
            select(User).where(User.email == "admin@politis.local")
        )
        assert user is not None

        user.failed_login_count = settings.login_max_failed_attempts
        user.locked_until = now() - timedelta(seconds=1)
        db.commit()

    with client:
        response = login()
        assert response.status_code == 303

    with SessionLocal() as db:
        user = db.scalar(
            select(User).where(User.email == "admin@politis.local")
        )
        assert user is not None
        assert user.failed_login_count == 0
        assert user.locked_until is None


def test_csrf_rejects_missing_and_invalid_token():
    with client:
        missing = client.post(
            '/login',
            data={'email': 'admin@politis.local', 'password': 'PolitisDemo!'},
            follow_redirects=False,
        )
        assert missing.status_code == 422

        invalid = client.post(
            '/login',
            data={
                'email': 'admin@politis.local',
                'password': 'PolitisDemo!',
                'csrf_token': 'invalid-token',
            },
            follow_redirects=False,
        )
        assert invalid.status_code == 403
        assert invalid.json()['detail'] == 'Invalid CSRF token.'


def test_csrf_blocks_authenticated_post_without_token():
    with client:
        auth()
        denied = client.post(
            '/projects',
            data={
                'title': 'Blocked project',
                'code': 'CSRF-001',
                'description': 'Should be rejected',
                'status_value': 'draft',
            },
            follow_redirects=False,
        )
        assert denied.status_code == 422

        allowed = post_with_csrf(
            '/projects',
            data={
                'title': 'Allowed project',
                'code': 'CSRF-002',
                'description': 'Should pass',
                'status_value': 'draft',
            },
            follow_redirects=False,
        )
        assert allowed.status_code == 303


def test_organisation_isolation_across_project_study_and_participant_endpoints():
    from app.models import Organisation, User
    from app.security import hash_password
    with client:
        client.cookies.clear()
        auth()
        code = unique_value('ORGISO').upper()
        project = post_with_csrf(
            '/projects',
            data={
                'title': f'Isolation project {code}',
                'code': code,
                'description': 'Org isolation test',
                'status_value': 'live',
            },
            follow_redirects=False,
        )
        assert project.status_code == 303
        project_id = int(project.headers['location'].split('/')[-1])

        study = post_with_csrf(
            f'/projects/{project_id}/studies',
            data={
                'title': f'Isolation study {code}',
                'code': f'{code}S',
                'description': 'Org isolation test',
                'methodology': 'diary',
                'status_value': 'recruiting',
            },
            follow_redirects=False,
        )
        assert study.status_code == 303
        study_id = int(study.headers['location'].split('/')[-1])

        participant = post_with_csrf(
            '/participants',
            data={
                'reference': f'{code}P',
                'name': f'Participant {code}',
                'email': f'{code.lower()}@example.org',
                'phone': '',
                'status_value': 'prospective',
                'consent_status': 'pending',
                'communication_preference': 'email',
                'tags': '',
                'notes': '',
            },
            follow_redirects=False,
        )
        assert participant.status_code == 303
        participant_id = int(participant.headers['location'].split('/')[-1])
        post_with_csrf(f'/studies/{study_id}/enrol', data={'participant_id': participant_id}, follow_redirects=False)
        second_email = f"{unique_value('owner2')}@example.org"
        second_password = 'SecurePass123!'
        with SessionLocal() as db:
            second_org = Organisation(name=unique_value('Org Two'), slug=unique_value('org-two').lower())
            db.add(second_org); db.flush()
            db.add(User(organisation_id=second_org.id, name='Second Owner', email=second_email, password_hash=hash_password(second_password), role='owner'))
            db.commit()

        client.cookies.clear()
        login_response = login_as(second_email, second_password)
        assert login_response.status_code == 303

        assert client.get(f'/projects/{project_id}').status_code == 404
        assert client.get(f'/studies/{study_id}').status_code == 404
        assert client.get(f'/participants/{participant_id}').status_code == 404

        denied_update = post_with_csrf(
            f'/participants/{participant_id}/update',
            data={
                'name': 'Should Fail',
                'email': '',
                'phone': '',
                'status_value': 'prospective',
                'consent_status': 'pending',
                'communication_preference': 'email',
                'tags': '',
                'notes': '',
                'demographics_json': '{}',
            },
            follow_redirects=False,
        )
        assert denied_update.status_code == 404


def test_researcher_cannot_access_admin_surfaces_or_actions():
    from app.models import User
    from app.security import hash_password
    with client:
        client.cookies.clear()
        auth()
        researcher_email = f"{unique_value('researcher-admin-block')}@example.org"
        researcher_password = 'SecurePass123!'
        with SessionLocal() as db:
            owner = db.scalar(select(User).where(User.email == 'admin@politis.local'))
            db.add(User(organisation_id=owner.organisation_id, name='Researcher Blocked', email=researcher_email, password_hash=hash_password(researcher_password), role='researcher'))
            db.commit()

        client.cookies.clear()
        login_response = login_as(researcher_email, researcher_password)
        assert login_response.status_code == 303

        for path in ['/researchers', '/audit', '/outbox']:
            assert client.get(path).status_code == 403

        denied_invite = post_with_csrf(
            '/researchers/invite',
            data={'name': 'Nope', 'email': f"{unique_value('x')}@example.org", 'role': 'researcher'},
            follow_redirects=False,
        )
        assert denied_invite.status_code == 403


def test_restricted_researcher_cannot_access_unassigned_study_or_participant_records():
    from app.models import User
    from app.security import hash_password
    with client:
        client.cookies.clear()
        auth()
        code = unique_value('SCOPE').upper()
        project = post_with_csrf('/projects', data={'title': f'Scope project {code}', 'code': code, 'description': '', 'status_value': 'live'}, follow_redirects=False)
        project_id = int(project.headers['location'].split('/')[-1])
        study = post_with_csrf(
            f'/projects/{project_id}/studies',
            data={'title': f'Scope study {code}', 'code': f'{code}S', 'description': '', 'methodology': 'diary', 'status_value': 'recruiting'},
            follow_redirects=False,
        )
        study_id = int(study.headers['location'].split('/')[-1])
        participant = post_with_csrf(
            '/participants',
            data={
                'reference': f'{code}P',
                'name': f'Scoped Participant {code}',
                'email': f'{code.lower()}@example.org',
                'phone': '',
                'status_value': 'prospective',
                'consent_status': 'pending',
                'communication_preference': 'email',
                'tags': '',
                'notes': '',
            },
            follow_redirects=False,
        )
        participant_id = int(participant.headers['location'].split('/')[-1])
        post_with_csrf(f'/studies/{study_id}/enrol', data={'participant_id': participant_id}, follow_redirects=False)

        researcher_email = f"{unique_value('restricted')}@example.org"
        researcher_password = 'SecurePass123!'
        with SessionLocal() as db:
            owner = db.scalar(select(User).where(User.email == 'admin@politis.local'))
            db.add(User(organisation_id=owner.organisation_id, name='Restricted Researcher', email=researcher_email, password_hash=hash_password(researcher_password), role='researcher'))
            db.commit()

        client.cookies.clear()
        login_response = login_as(researcher_email, researcher_password)
        assert login_response.status_code == 303

        dashboard = client.get('/')
        assert dashboard.status_code == 200
        assert f'Scope study {code}' not in dashboard.text

        projects_page = client.get('/projects')
        assert projects_page.status_code == 200
        assert f'Scope project {code}' not in projects_page.text
        assert client.get(f'/projects/{project_id}').status_code == 403

        studies_page = client.get('/studies')
        assert studies_page.status_code == 200
        assert f'Scope study {code}' not in studies_page.text
        assert client.get(f'/studies/{study_id}').status_code == 403

        participants_page = client.get('/participants')
        assert participants_page.status_code == 200
        assert f'Scoped Participant {code}' not in participants_page.text
        assert client.get(f'/participants/{participant_id}').status_code == 403


def test_researcher_with_view_access_can_read_study_participant_but_not_edit_study():
    from app.models import Activity, ActivityResponse, ResearchAnalysisSuggestion, StudyAccess, User
    from app.security import hash_password
    with client:
        client.cookies.clear()
        auth()
        code = unique_value('VIEW').upper()
        project = post_with_csrf('/projects', data={'title': f'View project {code}', 'code': code, 'description': '', 'status_value': 'live'}, follow_redirects=False)
        project_id = int(project.headers['location'].split('/')[-1])
        study = post_with_csrf(
            f'/projects/{project_id}/studies',
            data={'title': f'View study {code}', 'code': f'{code}S', 'description': '', 'methodology': 'diary', 'status_value': 'recruiting'},
            follow_redirects=False,
        )
        study_id = int(study.headers['location'].split('/')[-1])
        participant = post_with_csrf(
            '/participants',
            data={
                'reference': f'{code}P',
                'name': f'View Participant {code}',
                'email': f'{code.lower()}@example.org',
                'phone': '',
                'status_value': 'prospective',
                'consent_status': 'pending',
                'communication_preference': 'email',
                'tags': '',
                'notes': '',
            },
            follow_redirects=False,
        )
        participant_id = int(participant.headers['location'].split('/')[-1])
        post_with_csrf(f'/studies/{study_id}/enrol', data={'participant_id': participant_id}, follow_redirects=False)
        assert post_with_csrf(
            f'/studies/{study_id}/codebook',
            data={'name': 'Read-only visible code', 'definition': 'Existing analysis', 'parent_code_id': ''},
            follow_redirects=False,
        ).status_code == 303
        assert post_with_csrf(
            f'/studies/{study_id}/findings',
            data={'title': 'Read-only visible finding', 'body': 'A researcher-authored conclusion.'},
            follow_redirects=False,
        ).status_code == 303

        researcher_email = f"{unique_value('viewer')}@example.org"
        researcher_password = 'SecurePass123!'
        with SessionLocal() as db:
            owner = db.scalar(select(User).where(User.email == 'admin@politis.local'))
            researcher = User(organisation_id=owner.organisation_id, name='View Researcher', email=researcher_email, password_hash=hash_password(researcher_password), role='researcher')
            db.add(researcher); db.flush()
            db.add(StudyAccess(organisation_id=owner.organisation_id, study_id=study_id, user_id=researcher.id, permission='view', created_by_id=owner.id))
            activity = Activity(organisation_id=owner.organisation_id, study_id=study_id, title='Read-only AI source')
            db.add(activity); db.flush()
            source_response = ActivityResponse(organisation_id=owner.organisation_id, study_id=study_id, activity_id=activity.id, participant_id=participant_id, value_json='{"text":"Read-only source"}', status='submitted')
            db.add(source_response); db.flush()
            read_only_suggestion = ResearchAnalysisSuggestion(organisation_id=owner.organisation_id, study_id=study_id, source_response_id=source_response.id, source_snapshot='Read-only source', provisional_insight='Read-only visible AI suggestion')
            db.add(read_only_suggestion); db.flush()
            suggestion_id = read_only_suggestion.id
            source_response_id = source_response.id
            from app.models import ResearchCode
            code_row = db.scalar(select(ResearchCode).where(ResearchCode.study_id == study_id, ResearchCode.name == 'Read-only visible code'))
            code_id = code_row.id
            db.commit()

        client.cookies.clear()
        login_response = login_as(researcher_email, researcher_password)
        assert login_response.status_code == 303

        dashboard = client.get('/')
        assert dashboard.status_code == 200
        assert f'View study {code}' in dashboard.text

        projects_page = client.get('/projects')
        assert projects_page.status_code == 200
        assert f'View project {code}' in projects_page.text
        project_detail = client.get(f'/projects/{project_id}')
        assert project_detail.status_code == 200
        assert f'View study {code}' in project_detail.text

        assert client.get(f'/studies/{study_id}').status_code == 200
        assert client.get(f'/participants/{participant_id}').status_code == 200
        findings = client.get(f'/studies/{study_id}/findings')
        assert findings.status_code == 200
        assert 'Read-only visible finding' in findings.text
        assert 'Create a researcher finding' not in findings.text
        assert 'Link analytical material' not in findings.text
        assert 'Finding actions' not in findings.text
        analysis = client.get(f'/projects/{project_id}/workspace/analysis')
        assert analysis.status_code == 200
        assert 'Read-only visible AI suggestion' in analysis.text
        assert f'/workspace/entries?participant_id={participant_id}&amp;prompt_id=' in analysis.text
        assert f'#response-{source_response_id}' in analysis.text
        assert 'Open authoritative source entry' in analysis.text
        assert 'Accept for researcher consideration' not in analysis.text
        assert 'Convert to a new researcher-authored finding' not in analysis.text
        history = client.get(f'/projects/{project_id}/workspace/audit')
        assert history.status_code == 200
        assert 'Research Finding · Created' in history.text
        export_page = client.get(f'/projects/{project_id}/workspace/export')
        assert export_page.status_code == 200
        assert 'Download structured ZIP' in export_page.text
        exported = post_with_csrf(
            f'/projects/{project_id}/workspace/export',
            data={'study_id': str(study_id)},
            follow_redirects=False,
        )
        assert exported.status_code == 200
        assert exported.headers['content-type'] == 'application/zip'
        assert exported.headers['cache-control'] == 'no-store'
        assert exported.headers['x-content-type-options'] == 'nosniff'
        assert exported.headers['content-disposition'] == (
            f'attachment; filename="analysis-workbench-project-{project_id}.zip"'
        )
        with ZipFile(BytesIO(exported.content)) as archive:
            manifest = json.loads(archive.read('manifest.json'))
            findings_export = json.loads(archive.read('findings.json'))
            suggestions_export = json.loads(archive.read('ai_suggestions.json'))
        assert manifest['studies'] == [{'id': study_id, 'title': f'View study {code}'}]
        assert [row['title'] for row in findings_export] == ['Read-only visible finding']
        assert [row['provisional_insight'] for row in suggestions_export] == [
            'Read-only visible AI suggestion'
        ]
        assert post_with_csrf(
            f'/projects/{project_id}/workspace/export',
            data={'study_id': '999999'},
            follow_redirects=False,
        ).status_code == 404
        assert post_with_csrf(
            f'/projects/{project_id}/workspace/export',
            data={'study_id': '-1'},
            follow_redirects=False,
        ).status_code == 422
        with SessionLocal() as db:
            from app.models import AuditEvent
            assert db.scalar(select(AuditEvent).where(
                AuditEvent.action == 'analysis_export.created',
                AuditEvent.project_id == project_id,
                AuditEvent.study_id == study_id,
            )) is not None
        assert post_with_csrf(
            f'/studies/{study_id}/research-analysis/{suggestion_id}/review',
            data={'decision': 'accepted', 'note': ''},
            follow_redirects=False,
        ).status_code == 403
        assert post_with_csrf(
            f'/studies/{study_id}/findings',
            data={'title': 'Blocked finding', 'body': 'Must not be created.'},
            follow_redirects=False,
        ).status_code == 403

        denied_edit = post_with_csrf(
            f'/studies/{study_id}/activities',
            data={
                'title': 'Blocked edit',
                'prompt': '',
                'activity_type': 'long_text',
                'options': '',
                'required': 'true',
                'release_offset_days': '0',
                'due_offset_days': '',
            },
            follow_redirects=False,
        )
        assert denied_edit.status_code == 403
        canvas = client.get(f'/studies/{study_id}/canvas')
        assert canvas.status_code == 200
        assert 'Read-only visible code' in canvas.text
        assert 'Connect objects' not in canvas.text
        assert post_with_csrf(
            f'/studies/{study_id}/canvas/nodes',
            data={'object_ref': f'code:{code_id}'},
            follow_redirects=False,
        ).status_code == 303
        forged_relationship = post_with_csrf(
            f'/studies/{study_id}/canvas/relationships',
            data={
                'source_ref': f'code:{code_id}',
                'relationship_type': 'supports',
                'target_ref': f'code:{code_id}',
                'rationale': 'Not permitted',
            },
            follow_redirects=False,
        )
        assert forged_relationship.status_code == 403


def test_researcher_message_requires_participant_enrolment_in_study():
    with client:
        client.cookies.clear()
        auth()
        code = unique_value('MSGISO').upper()
        project = post_with_csrf('/projects', data={'title': f'Message project {code}', 'code': code, 'description': '', 'status_value': 'live'}, follow_redirects=False)
        project_id = int(project.headers['location'].split('/')[-1])

        study_a = post_with_csrf(
            f'/projects/{project_id}/studies',
            data={'title': f'Message study A {code}', 'code': f'{code}A', 'description': '', 'methodology': 'diary', 'status_value': 'recruiting'},
            follow_redirects=False,
        )
        study_a_id = int(study_a.headers['location'].split('/')[-1])
        study_b = post_with_csrf(
            f'/projects/{project_id}/studies',
            data={'title': f'Message study B {code}', 'code': f'{code}B', 'description': '', 'methodology': 'diary', 'status_value': 'recruiting'},
            follow_redirects=False,
        )
        study_b_id = int(study_b.headers['location'].split('/')[-1])

        participant = post_with_csrf(
            '/participants',
            data={
                'reference': f'{code}P',
                'name': f'Message Participant {code}',
                'email': f'{code.lower()}@example.org',
                'phone': '',
                'status_value': 'prospective',
                'consent_status': 'pending',
                'communication_preference': 'email',
                'tags': '',
                'notes': '',
            },
            follow_redirects=False,
        )
        participant_id = int(participant.headers['location'].split('/')[-1])
        post_with_csrf(f'/studies/{study_a_id}/enrol', data={'participant_id': participant_id}, follow_redirects=False)

        denied = post_with_csrf(
            f'/participants/{participant_id}/message',
            data={'study_id': study_b_id, 'body': 'Should fail', 'internal_note': 'true'},
            follow_redirects=False,
        )
        assert denied.status_code == 400

        allowed = post_with_csrf(
            f'/participants/{participant_id}/message',
            data={'study_id': study_a_id, 'body': 'Allowed', 'internal_note': 'true'},
            follow_redirects=False,
        )
        assert allowed.status_code == 303


def test_researcher_message_route_preserves_sender_audit_and_redirect_semantics():
    from app.models import AuditEvent, ParticipantMessage

    with client:
        client.cookies.clear()
        auth()
        code = unique_value('MSGROUTE').upper()
        project = post_with_csrf('/projects', data={'title': f'Message route project {code}', 'code': code, 'description': '', 'status_value': 'live'}, follow_redirects=False)
        project_id = int(project.headers['location'].split('/')[-1])

        study = post_with_csrf(
            f'/projects/{project_id}/studies',
            data={'title': f'Message route study {code}', 'code': f'{code}A', 'description': '', 'methodology': 'diary', 'status_value': 'recruiting'},
            follow_redirects=False,
        )
        study_id = int(study.headers['location'].split('/')[-1])

        participant_created = post_with_csrf(
            '/participants',
            data={
                'reference': f'{code}P',
                'name': f'Message Route Participant {code}',
                'email': f'{code.lower()}@example.org',
                'phone': '',
                'status_value': 'prospective',
                'consent_status': 'pending',
                'communication_preference': 'email',
                'tags': '',
                'notes': '',
            },
            follow_redirects=False,
        )
        participant_id = int(participant_created.headers['location'].split('/')[-1])
        post_with_csrf(f'/studies/{study_id}/enrol', data={'participant_id': participant_id}, follow_redirects=False)

        response = post_with_csrf(
            f'/participants/{participant_id}/message',
            data={'study_id': study_id, 'body': '  routed note  ', 'internal_note': 'true'},
            follow_redirects=False,
        )
        assert response.status_code == 303
        assert response.headers['location'] == f'/participants/{participant_id}#messages'

        with SessionLocal() as db:
            message = db.scalar(
                select(ParticipantMessage)
                .where(ParticipantMessage.participant_id == participant_id)
                .order_by(ParticipantMessage.id.desc())
            )
            assert message is not None
            assert message.sender_type == 'researcher'
            assert message.sender_user_id is not None
            assert message.body == 'routed note'
            assert message.internal_note is True

            audit_row = db.scalar(
                select(AuditEvent)
                .where(
                    AuditEvent.action == 'message.created',
                    AuditEvent.entity_type == 'participant',
                    AuditEvent.entity_id == str(participant_id),
                )
                .order_by(AuditEvent.id.desc())
            )
            assert audit_row is not None
            assert audit_row.detail == 'internal'


def test_participant_message_route_preserves_validation_and_storage_semantics():
    from app.models import OutboxEmail, ParticipantMessage

    with client:
        client.cookies.clear()
        auth()
        code = unique_value('MSGPORTAL').upper()
        project = post_with_csrf('/projects', data={'title': f'Portal message project {code}', 'code': code, 'description': '', 'status_value': 'live'}, follow_redirects=False)
        project_id = int(project.headers['location'].split('/')[-1])
        study = post_with_csrf(
            f'/projects/{project_id}/studies',
            data={'title': f'Portal message study {code}', 'code': f'{code}A', 'description': '', 'methodology': 'diary', 'status_value': 'recruiting'},
            follow_redirects=False,
        )
        study_id = int(study.headers['location'].split('/')[-1])
        participant_created = post_with_csrf(
            '/participants',
            data={
                'reference': f'{code}P',
                'name': f'Portal Message Participant {code}',
                'email': f'{code.lower()}@example.org',
                'phone': '',
                'status_value': 'prospective',
                'consent_status': 'pending',
                'communication_preference': 'email',
                'tags': '',
                'notes': '',
            },
            follow_redirects=False,
        )
        participant_id = int(participant_created.headers['location'].split('/')[-1])

        post_with_csrf(f'/studies/{study_id}/enrol', data={'participant_id': participant_id}, follow_redirects=False)
        post_with_csrf(f'/studies/{study_id}/invite/{participant_id}', follow_redirects=False)

        with SessionLocal() as db:
            invite_email = db.scalar(
                select(OutboxEmail)
                .where(OutboxEmail.recipient == f'{code.lower()}@example.org')
                .order_by(OutboxEmail.id.desc())
            )
            assert invite_email is not None
            token = invite_email.body.split('token=')[1].strip()

        client.get(f'/join-study?token={token}')
        consent = post_with_csrf('/join-study', data={'consent': 'true'}, follow_redirects=False)
        assert consent.status_code == 303

        empty = post_with_csrf('/participant-portal/message', data={'body': '   '}, follow_redirects=False)
        assert empty.status_code == 400

        created = post_with_csrf('/participant-portal/message', data={'body': '  hello research  '}, follow_redirects=False)
        assert created.status_code == 303
        assert created.headers['location'] == '/participant-portal#messages'

        with SessionLocal() as db:
            message = db.scalar(
                select(ParticipantMessage)
                .where(ParticipantMessage.participant_id == participant_id, ParticipantMessage.study_id == study_id)
                .order_by(ParticipantMessage.id.desc())
            )
            assert message is not None
            assert message.sender_type == 'participant'
            assert message.sender_user_id is None
            assert message.internal_note is False
            assert message.body == 'hello research'


def test_researcher_message_workspace_separates_visibility_and_tracks_read_state():
    from app.models import AuditEvent, Participant, ParticipantMessage, User

    context = _prepare_participant_api_activity_response_context('researcher-message-workspace')
    with SessionLocal() as db:
        actor = db.scalar(select(User).where(User.email == 'admin@politis.local'))
        assert actor is not None
        participant = db.get(Participant, context['participant_id'])
        assert participant is not None
        participant_reference = participant.reference
        participant_visible = ParticipantMessage(
            organisation_id=actor.organisation_id,
            study_id=context['study_id'],
            participant_id=context['participant_id'],
            sender_type='participant',
            body='Participant message needing a response',
            internal_note=False,
        )
        researcher_visible = ParticipantMessage(
            organisation_id=actor.organisation_id,
            study_id=context['study_id'],
            participant_id=context['participant_id'],
            sender_type='researcher',
            sender_user_id=actor.id,
            body='Existing participant-visible reply',
            internal_note=False,
        )
        private_note = ParticipantMessage(
            organisation_id=actor.organisation_id,
            study_id=context['study_id'],
            participant_id=context['participant_id'],
            sender_type='researcher',
            sender_user_id=actor.id,
            body='Private research context must stay internal',
            internal_note=True,
        )
        db.add_all([participant_visible, researcher_visible, private_note])
        db.commit()
        participant_message_id = participant_visible.id
        researcher_message_id = researcher_visible.id
        private_note_id = private_note.id

    with client:
        auth()
        index = client.get('/messages', follow_redirects=False)
        assert index.status_code == 200
        assert 'Researcher communications' in index.text
        assert '1 new' in index.text
        assert f'/messages/{context["study_id"]}/{context["participant_id"]}' in index.text
        assert 'Private research context must stay internal' not in index.text
        assert 'href="/messages"' in index.text

        unread_only = client.get('/messages?status_filter=unread', follow_redirects=False)
        assert unread_only.status_code == 200
        assert '1 new' in unread_only.text

        conversation = client.get(
            f'/messages/{context["study_id"]}/{context["participant_id"]}',
            follow_redirects=False,
        )
        assert conversation.status_code == 200
        assert 'Visible to participant' in conversation.text
        assert 'Participant message needing a response' in conversation.text
        assert 'Existing participant-visible reply' in conversation.text
        assert 'Private workspace' in conversation.text
        assert 'Private research context must stay internal' in conversation.text
        assert 'name="internal_note"' not in conversation.text
        assert 'action="/messages/' in conversation.text
        assert '/notes"' in conversation.text

        participant_record = client.get(f'/participants/{context["participant_id"]}')
        assert participant_record.status_code == 200
        assert 'Participant-visible messages' in participant_record.text
        assert 'Internal research notes' in participant_record.text
        assert 'name="internal_note"' not in participant_record.text

        visible_send = post_with_csrf(
            f'/messages/{context["study_id"]}/{context["participant_id"]}',
            data={'body': 'New message for participant portal'},
            follow_redirects=False,
        )
        assert visible_send.status_code == 303
        assert visible_send.headers['location'].endswith('#conversation')

        internal_send = post_with_csrf(
            f'/messages/{context["study_id"]}/{context["participant_id"]}/notes',
            data={'body': 'New private research note'},
            follow_redirects=False,
        )
        assert internal_send.status_code == 303
        assert internal_send.headers['location'].endswith('#internal-notes')

        empty_send = post_with_csrf(
            f'/messages/{context["study_id"]}/{context["participant_id"]}',
            data={'body': '   '},
            follow_redirects=False,
        )
        assert empty_send.status_code == 400

        refreshed_index = client.get(f'/messages?q={participant_reference}')
        assert '1 new' not in refreshed_index.text
        assert 'Up to date' in refreshed_index.text

    with SessionLocal() as db:
        participant_message = db.get(ParticipantMessage, participant_message_id)
        researcher_message = db.get(ParticipantMessage, researcher_message_id)
        private_note = db.get(ParticipantMessage, private_note_id)
        assert participant_message is not None and participant_message.read_at is not None
        assert researcher_message is not None and researcher_message.read_at is None
        assert private_note is not None and private_note.read_at is None
        visible_created = db.scalar(
            select(ParticipantMessage).where(ParticipantMessage.body == 'New message for participant portal')
        )
        internal_created = db.scalar(
            select(ParticipantMessage).where(ParticipantMessage.body == 'New private research note')
        )
        assert visible_created is not None and visible_created.internal_note is False
        assert internal_created is not None and internal_created.internal_note is True
        assert db.scalar(
            select(AuditEvent).where(
                AuditEvent.action == 'message.participant_visible_created',
                AuditEvent.entity_id == str(visible_created.id),
            )
        ) is not None
        assert db.scalar(
            select(AuditEvent).where(
                AuditEvent.action == 'message.internal_note_created',
                AuditEvent.entity_id == str(internal_created.id),
            )
        ) is not None

    with client:
        client.cookies.delete('session')
        participant_portal = client.get('/participant-portal', follow_redirects=False)
        assert participant_portal.status_code == 200
        assert 'New message for participant portal' in participant_portal.text
        assert 'New private research note' not in participant_portal.text

    with SessionLocal() as db:
        visible_created = db.scalar(
            select(ParticipantMessage).where(ParticipantMessage.body == 'New message for participant portal')
        )
        internal_created = db.scalar(
            select(ParticipantMessage).where(ParticipantMessage.body == 'New private research note')
        )
        assert visible_created is not None and visible_created.read_at is not None
        assert internal_created is not None and internal_created.read_at is None


def test_researcher_message_filters_accept_blank_study_and_preserve_strict_scope():
    from app.models import ParticipantMessage, Project, Study

    context = _prepare_participant_api_activity_response_context('researcher-message-filters')
    other_study_title = unique_value('Other organisation message study')
    with SessionLocal() as db:
        actor = db.scalar(select(User).where(User.email == 'admin@politis.local'))
        scoped_study = db.get(Study, context['study_id'])
        assert actor is not None and scoped_study is not None
        db.add(
            ParticipantMessage(
                organisation_id=actor.organisation_id,
                study_id=context['study_id'],
                participant_id=context['participant_id'],
                sender_type='participant',
                body='Unread message for filter coverage',
                internal_note=False,
            )
        )
        other_org = Organisation(
            name=unique_value('Other message filter org'),
            slug=unique_value('other-message-filter-org').lower(),
        )
        db.add(other_org)
        db.flush()
        other_project = Project(
            organisation_id=other_org.id,
            title='Other message filter project',
            code=unique_value('OTHER-MSG-FILTER').upper(),
            status='live',
            created_by_id=actor.id,
        )
        db.add(other_project)
        db.flush()
        other_study = Study(
            organisation_id=other_org.id,
            project_id=other_project.id,
            title=other_study_title,
            code=unique_value('OTHER-MSG-STUDY').upper(),
            methodology='diary',
            status='recruiting',
            created_by_id=actor.id,
        )
        db.add(other_study)
        db.commit()
        study_id = scoped_study.id
        study_title = scoped_study.title
        inaccessible_study_id = other_study.id

    with client:
        auth()

        unfiltered = client.get('/messages', follow_redirects=False)
        assert unfiltered.status_code == 200
        assert '<option value="" selected>All accessible studies</option>' in unfiltered.text
        assert '<option value="" selected>All conversations</option>' in unfiltered.text

        unread_all_studies = client.get('/messages?status_filter=unread', follow_redirects=False)
        assert unread_all_studies.status_code == 200
        assert '<option value="" selected>All accessible studies</option>' in unread_all_studies.text
        assert '<option value="unread" selected>Needs a response</option>' in unread_all_studies.text
        assert study_title in unread_all_studies.text

        blank_study = client.get('/messages?study_id=&status_filter=unread', follow_redirects=False)
        assert blank_study.status_code == 200
        assert '<option value="" selected>All accessible studies</option>' in blank_study.text
        assert '<option value="unread" selected>Needs a response</option>' in blank_study.text

        selected_study = client.get(f'/messages?study_id={study_id}', follow_redirects=False)
        assert selected_study.status_code == 200
        assert f'<option value="{study_id}" selected>{study_title}</option>' in selected_study.text
        assert '<option value="" selected>All conversations</option>' in selected_study.text

        selected_study_unread = client.get(
            f'/messages?study_id={study_id}&status_filter=unread',
            follow_redirects=False,
        )
        assert selected_study_unread.status_code == 200
        assert f'<option value="{study_id}" selected>{study_title}</option>' in selected_study_unread.text
        assert '<option value="unread" selected>Needs a response</option>' in selected_study_unread.text

        malformed = client.get('/messages?study_id=abc', follow_redirects=False)
        assert malformed.status_code == 422
        assert malformed.json()['detail'][0]['loc'] == ['query', 'study_id']

        inaccessible = client.get(
            f'/messages?study_id={inaccessible_study_id}',
            follow_redirects=False,
        )
        assert inaccessible.status_code == 403
        assert other_study_title not in inaccessible.text
        assert other_study_title not in unfiltered.text


def test_researcher_message_workspace_enforces_organisation_scope_and_observer_is_read_only():
    from app.models import Organisation, OrganisationMembership, Participant, Project, Study, StudyEnrolment
    from app.security import hash_password

    context = _prepare_participant_api_activity_response_context('researcher-message-scope')
    observer_email = f'{unique_value("message-observer")}@example.org'
    observer_password = 'SecurePass123!'
    with SessionLocal() as db:
        scoped_study = db.get(Study, context['study_id'])
        assert scoped_study is not None
        observer = User(
            organisation_id=scoped_study.organisation_id,
            name='Message Observer',
            email=observer_email,
            password_hash=hash_password(observer_password),
            role='observer',
        )
        db.add(observer)
        db.flush()
        db.add(OrganisationMembership(user_id=observer.id, organisation_id=scoped_study.organisation_id, role='observer'))

        other_org = Organisation(name=unique_value('Other message org'), slug=unique_value('other-message-org').lower())
        db.add(other_org)
        db.flush()
        other_project = Project(
            organisation_id=other_org.id,
            title='Other message project',
            code=unique_value('OTHER-MSG').upper(),
            status='live',
            created_by_id=observer.id,
        )
        db.add(other_project)
        db.flush()
        other_study = Study(
            organisation_id=other_org.id,
            project_id=other_project.id,
            title='Other organisation private study',
            code=unique_value('OTHER-STUDY').upper(),
            methodology='diary',
            status='recruiting',
            created_by_id=observer.id,
        )
        other_participant = Participant(
            organisation_id=other_org.id,
            reference=unique_value('OTHER-P').upper(),
            name='Other Organisation Participant',
            status='active',
            consent_status='granted',
            communication_preference='none',
            created_by_id=observer.id,
        )
        db.add_all([other_study, other_participant])
        db.flush()
        db.add(
            StudyEnrolment(
                organisation_id=other_org.id,
                study_id=other_study.id,
                participant_id=other_participant.id,
                status='enrolled',
            )
        )
        db.commit()
        other_study_id = other_study.id
        other_participant_id = other_participant.id

    with client:
        client.cookies.clear()
        login_as(observer_email, observer_password)
        index = client.get('/messages')
        assert index.status_code == 200
        assert 'Other organisation private study' not in index.text

        conversation = client.get(
            f'/messages/{context["study_id"]}/{context["participant_id"]}',
            follow_redirects=False,
        )
        assert conversation.status_code == 200
        assert 'Send to participant portal' not in conversation.text
        assert 'Add internal note' not in conversation.text

        denied_send = post_with_csrf(
            f'/messages/{context["study_id"]}/{context["participant_id"]}',
            data={'body': 'observer must not send'},
            follow_redirects=False,
        )
        assert denied_send.status_code == 403

        cross_org = client.get(
            f'/messages/{other_study_id}/{other_participant_id}',
            follow_redirects=False,
        )
        assert cross_org.status_code == 404


def hosted_settings(**overrides):
    data = {
        'environment': 'production',
        'secret_key': 'VeryStrongSecretKey!WithLength12345',
        'database_url': 'postgresql+psycopg://pcip:strongpassword@db.example.org:5432/pcip?sslmode=require',
        'cookie_secure': True,
        'session_cookie_secure': True,
        'base_url': 'https://pilot.example.org',
        'trusted_hosts': 'pilot.example.org',
        'allowed_origins': 'https://pilot.example.org',
        'azure_defender_webhook_secret': 'required-webhook-secret',
        'seed_demo_data': False,
    }
    data.update(overrides)
    return SimpleNamespace(**data)


@pytest.mark.parametrize(
    ('override', 'expected_fragment'),
    [
        ({'secret_key': 'dev-only-change-me'}, 'SECRET_KEY'),
        ({'secret_key': 'short'}, 'SECRET_KEY'),
        ({'cookie_secure': False}, 'COOKIE_SECURE'),
        ({'session_cookie_secure': False}, 'SESSION_COOKIE_SECURE'),
        ({'base_url': 'http://pilot.example.org'}, 'BASE_URL'),
        ({'trusted_hosts': ''}, 'TRUSTED_HOSTS'),
        ({'trusted_hosts': 'localhost,pilot.example.org'}, 'TRUSTED_HOSTS'),
        ({'allowed_origins': ''}, 'ALLOWED_ORIGINS'),
        ({'allowed_origins': 'http://pilot.example.org'}, 'ALLOWED_ORIGINS'),
        ({'azure_defender_webhook_secret': ''}, 'AZURE_DEFENDER_WEBHOOK_SECRET'),
        ({'database_url': 'sqlite:///./data/app.db'}, 'DATABASE_URL'),
        ({'seed_demo_data': True}, 'SEED_DEMO_DATA'),
    ],
)
def test_hosted_startup_validation_rejects_insecure_settings(override, expected_fragment):
    candidate = hosted_settings(**override)
    with pytest.raises(RuntimeError) as exc:
        validate_runtime_settings(candidate)
    assert expected_fragment in str(exc.value)


def test_hosted_startup_validation_accepts_secure_settings():
    candidate = hosted_settings(
        secret_key='AnotherStrongKey!1234567890_WithEntropy',
        cookie_secure=True,
        session_cookie_secure=True,
        base_url='https://secure.pilot.example.org',
        trusted_hosts='secure.pilot.example.org',
        allowed_origins='https://secure.pilot.example.org',
    )
    validate_runtime_settings(candidate)


def test_azure_bicep_sets_required_secure_cookie_settings():
    bicep = Path('infra/main.bicep').read_text()
    assert "{ name: 'COOKIE_SECURE', value: 'true' }" in bicep
    assert "{ name: 'SESSION_COOKIE_SECURE', value: 'true' }" in bicep
    assert 'param runMigrations bool = false' in bicep
    assert "{ name: 'RUN_MIGRATIONS', value: string(runMigrations) }" in bicep


def test_migrations_are_automatic_only_in_local_compose():
    entrypoint = Path('entrypoint.sh').read_text()
    compose = Path('docker-compose.yml').read_text()
    assert '${RUN_MIGRATIONS:-false}' in entrypoint
    assert 'RUN_MIGRATIONS: "true"' in compose
    assert 'alembic upgrade head' in entrypoint
    assert 'continuing so the web service can expose health diagnostics' not in entrypoint
    assert '--lifespan off' not in entrypoint


def test_release_promotion_is_digest_pinned_and_protected_by_release_evidence():
    promotion = Path('.github/workflows/promote-release.yml').read_text()
    rollback = Path('.github/workflows/rollback-release.yml').read_text()
    legacy = Path('.github/workflows/deploy-azure.yml').read_text()

    assert 'The release commit must already be merged into main.' in promotion
    assert 'backup_recovery_point' in promotion
    assert 'current_alembic_revision' in promotion
    assert 'rollback_digest' in promotion
    assert 'environment: staging' in promotion
    assert 'environment: production' in promotion
    assert 'az acr import' in promotion
    assert 'source_acr: ${{ steps.source.outputs.source_acr }}' in promotion
    assert 'source_login_server: ${{ steps.source.outputs.source_login_server }}' in promotion
    assert 'SOURCE_ACR: ${{ needs.stage.outputs.source_acr }}' in promotion
    assert 'SOURCE_LOGIN_SERVER: ${{ needs.stage.outputs.source_login_server }}' in promotion
    assert 'DOCKER|${{ steps.source.outputs.source_login_server }}/$IMAGE_REPOSITORY@$IMAGE_DIGEST' in promotion
    assert '--source "$SOURCE_LOGIN_SERVER/$IMAGE_REPOSITORY@$IMAGE_DIGEST"' in promotion
    assert 'Source ACR login server could not be verified.' in promotion
    assert 'DOCKER|$PRODUCTION_ACR.azurecr.io/$IMAGE_REPOSITORY@$IMAGE_DIGEST' in promotion
    assert 'A digest, not a mutable tag, is required.' in rollback
    assert 'Production promotion must use the digest-pinned Promote PCIP release candidate workflow.' in legacy


def test_release_promotion_checks_readiness_separately_from_public_legal_routes():
    promotion = Path('.github/workflows/promote-release.yml').read_text()
    public_legal_routes = (
        'for route in privacy support terms cookies accessibility acceptable-use legal contact; do'
    )

    assert '"https://$host/health/ready"' in promotion
    assert promotion.count('"https://citizencentric.co.uk/health/ready"') == 0
    assert promotion.count(public_legal_routes) == 4
    assert 'for route in health privacy support terms cookies accessibility acceptable-use legal contact; do' not in promotion


def test_release_promotion_final_steady_state_accepts_continuous_readiness():
    promotion = Path('.github/workflows/promote-release.yml').read_text()
    candidate_check = promotion.partition('Verify the restarted production candidate and public legal routes')[2].partition(
        'Enable the approved production Rivermere startup runner'
    )[0]
    final_check = promotion.partition('Verify final production steady state after migrations are disabled')[2]

    assert 'Verify staging steady state after migrations are disabled' in promotion
    assert 'Verify final production steady state after migrations are disabled' in promotion
    assert 'saw_not_ready' not in candidate_check
    assert 'saw_not_ready' not in final_check
    assert 'saw_not_ready' not in promotion
    assert 'consecutive_ready=$((consecutive_ready + 1))' in final_check
    assert 'consecutive_ready=0' in final_check
    assert 'Production did not remain ready after migrations were disabled.' in final_check


def test_release_promotion_final_steady_state_verifies_flags_and_candidate_digest():
    promotion = Path('.github/workflows/promote-release.yml').read_text()
    final_check = promotion.partition('Verify final production steady state after migrations are disabled')[2]

    assert "RUN_MIGRATIONS was not restored to false." in final_check
    assert "RUN_RIVERMERE_PRODUCTION_DEMO_SEED was not false." in final_check
    assert 'RIVERMERE_DEMO_OWNER_USER_ID RIVERMERE_DEMO_OWNER_EMAIL RIVERMERE_DEMO_VERIFICATION_NOT_BEFORE' in final_check
    assert 'A transient Rivermere setting remains configured.' in final_check
    assert 'expected_image="DOCKER|$PRODUCTION_ACR.azurecr.io/$IMAGE_REPOSITORY@$IMAGE_DIGEST"' in final_check
    assert 'Production is not configured for the promoted candidate digest.' in final_check
    assert final_check.count('for route in privacy support terms cookies accessibility acceptable-use legal contact; do') == 1


def test_release_promotion_requires_the_serving_image_revision_for_production_readiness():
    promotion = Path('.github/workflows/promote-release.yml').read_text()
    candidate_check = promotion.partition('Verify the restarted production candidate and public legal routes')[2].partition(
        'Enable the approved production Rivermere startup runner'
    )[0]
    final_check = promotion.partition('Verify final production steady state after migrations are disabled')[2]

    for check in (candidate_check, final_check):
        assert 'EXPECTED_REVISION: ${{ needs.validate-release-evidence.outputs.release_sha }}' in check
        assert '[[ "$EXPECTED_REVISION" =~ ^[0-9a-f]{40}$ ]]' in check
        assert 'jq -e --arg expected_revision "$EXPECTED_REVISION"' in check
        assert '.status == "ready" and .revision == $expected_revision' in check
        # A missing, stale, malformed, or not-ready response resets the streak;
        # three responses from the serving candidate are required.
        assert 'consecutive_ready=0' in check
        assert 'consecutive_ready=$((consecutive_ready + 1))' in check
        assert 'if [ "$consecutive_ready" -ge 3 ]; then' in check


def test_readiness_revision_is_baked_from_the_image_build_revision():
    dockerfile = Path('Dockerfile').read_text()
    main = Path('app/main.py').read_text()

    assert 'ARG VCS_REF=unknown' in dockerfile
    assert 'APP_REVISION=$VCS_REF' in dockerfile
    assert 'APPLICATION_REVISION = os.environ.get("APP_REVISION", "unknown")' in main
    assert '"revision": APPLICATION_REVISION' in main


def test_readiness_reports_the_startup_captured_generation(monkeypatch):
    import app.main as main_module

    captured_generation = 'candidate-startup-generation'
    monkeypatch.setattr(main_module, 'STARTUP_GENERATION', captured_generation)
    monkeypatch.setenv('RELEASE_STARTUP_GENERATION', 'later-control-plane-value')
    with client:
        response = client.get('/health/ready')

    assert response.status_code == 200
    assert response.json()['startup_generation'] == captured_generation


def _qualifying_ready_streak(responses, expected_revision, expected_generation):
    streak = 0
    for response in responses:
        if (
            response.get('status') == 'ready'
            and response.get('revision') == expected_revision
            and response.get('startup_generation') == expected_generation
        ):
            streak += 1
            if streak == 3:
                return True
        else:
            streak = 0
    return False


def test_release_readiness_same_sha_old_generation_never_qualifies():
    old = {'status': 'ready', 'revision': 'a', 'startup_generation': 'old'}
    assert not _qualifying_ready_streak([old, old, old], 'a', 'new')


def test_release_readiness_same_sha_waits_for_three_new_generation_responses():
    old = {'status': 'ready', 'revision': 'a', 'startup_generation': 'old'}
    new = {'status': 'ready', 'revision': 'a', 'startup_generation': 'new'}
    assert _qualifying_ready_streak([old, old, new, new, new], 'a', 'new')


def test_release_readiness_stale_generation_resets_the_streak():
    old = {'status': 'ready', 'revision': 'a', 'startup_generation': 'old'}
    new = {'status': 'ready', 'revision': 'a', 'startup_generation': 'new'}
    assert _qualifying_ready_streak([new, new, old, new, new, new], 'a', 'new')


def test_release_readiness_rejects_wrong_revision_or_missing_generation():
    wrong_revision = {'status': 'ready', 'revision': 'old', 'startup_generation': 'new'}
    missing_generation = {'status': 'ready', 'revision': 'a'}
    assert not _qualifying_ready_streak([wrong_revision] * 3, 'a', 'new')
    assert not _qualifying_ready_streak([missing_generation] * 3, 'a', 'new')


def test_release_final_generation_is_distinct_from_the_candidate_generation():
    candidate = {'status': 'ready', 'revision': 'a', 'startup_generation': 'candidate'}
    final = {'status': 'ready', 'revision': 'a', 'startup_generation': 'final'}
    assert _qualifying_ready_streak([candidate, candidate, candidate], 'a', 'candidate')
    assert not _qualifying_ready_streak([candidate, candidate, candidate], 'a', 'final')
    assert _qualifying_ready_streak([candidate, final, final, final], 'a', 'final')


def test_release_workflow_arms_migrations_and_generation_together_and_fails_safe():
    promotion = Path('.github/workflows/promote-release.yml').read_text()
    candidate_deploy = promotion.partition('Promote the already-staged immutable artifact and run the one approved migration')[2].partition(
        'Verify the restarted production candidate and public legal routes'
    )[0]
    final_check = promotion.partition('Verify final production steady state after migrations are disabled')[2]

    assert 'RUN_MIGRATIONS=true RELEASE_STARTUP_GENERATION="$CANDIDATE_STARTUP_GENERATION"' in candidate_deploy
    assert 'if: ${{ always() && inputs.seed_rivermere_demo == false }}' in promotion
    assert 'RUN_MIGRATIONS=false RELEASE_STARTUP_GENERATION="$FINAL_STARTUP_GENERATION"' in promotion
    assert 'RUN_MIGRATIONS was not restored to false.' in final_check


def test_release_workflow_requires_generation_for_staging_and_production_without_an_outage():
    promotion = Path('.github/workflows/promote-release.yml').read_text()

    assert promotion.count('Generate staging startup generations') == 1
    assert promotion.count('Generate production startup generations') == 1
    assert promotion.count('.startup_generation == $expected_generation') >= 5
    assert promotion.count('consecutive_ready=$((consecutive_ready + 1))') >= 4
    assert 'saw_not_ready' not in promotion


def test_development_environment_allows_local_defaults():
    candidate = hosted_settings(
        environment='development',
        secret_key='dev-only-change-me',
        cookie_secure=False,
        session_cookie_secure=False,
        base_url='http://127.0.0.1:8000',
        trusted_hosts='127.0.0.1,localhost,testserver',
        allowed_origins='http://127.0.0.1:8000,http://localhost:8000,http://testserver',
    )
    validate_runtime_settings(candidate)


def test_test_environment_allows_local_defaults():
    candidate = hosted_settings(
        environment='test',
        secret_key='dev-only-change-me',
        cookie_secure=False,
        session_cookie_secure=False,
        base_url='http://127.0.0.1:8000',
        trusted_hosts='127.0.0.1,localhost,testserver',
        allowed_origins='http://127.0.0.1:8000,http://localhost:8000,http://testserver',
    )
    validate_runtime_settings(candidate)


@contextmanager
def with_rate_limit_settings(**overrides):
    names = [
        'rate_limit_enabled',
        'rate_limit_window_seconds',
        'rate_limit_login_ip',
        'rate_limit_login_account',
        'rate_limit_forgot_password_ip',
        'rate_limit_forgot_password_account',
        'rate_limit_password_reset_ip',
        'rate_limit_password_reset_token',
        'rate_limit_invitation_accept_ip',
        'rate_limit_invitation_accept_token',
        'rate_limit_portal_write_ip',
        'rate_limit_portal_write_token',
    ]
    original = {name: getattr(settings, name) for name in names}
    try:
        for name, value in overrides.items():
            setattr(settings, name, value)
        rate_limiter.reset()
        yield
    finally:
        for name, value in original.items():
            setattr(settings, name, value)
        rate_limiter.reset()


def test_login_rate_limit_sets_retry_after_and_audits_abuse():
    from app.models import AuditEvent
    with with_rate_limit_settings(rate_limit_enabled=True, rate_limit_window_seconds=60, rate_limit_login_ip=1, rate_limit_login_account=1):
        with client:
            client.cookies.clear()
            first = post_with_csrf('/login', data={'email': 'admin@politis.local', 'password': 'PolitisDemo!'}, follow_redirects=False)
            assert first.status_code == 303
            blocked = post_with_csrf('/login', data={'email': 'admin@politis.local', 'password': 'PolitisDemo!'}, follow_redirects=False)
            assert blocked.status_code == 429
            assert 'Retry-After' in blocked.headers
            assert 'Too many requests' in blocked.text

        with SessionLocal() as db:
            row = db.scalar(select(AuditEvent).where(AuditEvent.action == 'security.rate_limited').order_by(AuditEvent.id.desc()))
            assert row is not None
            assert row.detail.startswith('scope=login')


def test_in_memory_rate_limiter_bounds_unique_keys():
    limiter = InMemoryRateLimiter(max_keys=2)
    assert limiter.check('first', 2, 60) is None
    assert limiter.check('second', 2, 60) is None
    assert limiter.check('third', 2, 60) is None
    assert list(limiter._hits) == ['second', 'third']


def test_forgot_password_rate_limit_blocks_repeated_attempts():
    with with_rate_limit_settings(rate_limit_enabled=True, rate_limit_window_seconds=60, rate_limit_forgot_password_ip=1, rate_limit_forgot_password_account=1):
        with client:
            first = post_with_csrf('/forgot-password', data={'email': 'admin@politis.local'}, follow_redirects=False)
            assert first.status_code == 200
            blocked = post_with_csrf('/forgot-password', data={'email': 'admin@politis.local'}, follow_redirects=False)
            assert blocked.status_code == 429
            assert 'Retry-After' in blocked.headers


def test_password_reset_rate_limit_blocks_repeated_token_attempts():
    with with_rate_limit_settings(rate_limit_enabled=True, rate_limit_window_seconds=60, rate_limit_password_reset_ip=1, rate_limit_password_reset_token=1):
        with client:
            first = post_with_csrf('/reset-password', data={'token': 'invalid-token', 'password': 'SecurePass123!'}, follow_redirects=False)
            assert first.status_code == 400
            blocked = post_with_csrf('/reset-password', data={'token': 'invalid-token', 'password': 'SecurePass123!'}, follow_redirects=False)
            assert blocked.status_code == 429
            assert 'Retry-After' in blocked.headers


def test_invitation_acceptance_rate_limit_blocks_repeated_attempts():
    with with_rate_limit_settings(rate_limit_enabled=True, rate_limit_window_seconds=60, rate_limit_invitation_accept_ip=1, rate_limit_invitation_accept_token=1):
        with client:
            first_researcher = post_with_csrf('/accept-invitation', data={'token': 'invalid', 'password': 'SecurePass123!'}, follow_redirects=False)
            assert first_researcher.status_code == 400
            blocked_researcher = post_with_csrf('/accept-invitation', data={'token': 'invalid', 'password': 'SecurePass123!'}, follow_redirects=False)
            assert blocked_researcher.status_code == 429

            rate_limiter.reset()
            first_participant = post_with_csrf('/join-study', data={'token': 'invalid', 'consent': 'true'}, follow_redirects=False)
            assert first_participant.status_code == 400
            blocked_participant = post_with_csrf('/join-study', data={'token': 'invalid', 'consent': 'true'}, follow_redirects=False)
            assert blocked_participant.status_code == 429


def test_participant_portal_write_rate_limit_blocks_repeated_attempts():
    with with_rate_limit_settings(rate_limit_enabled=True, rate_limit_window_seconds=60, rate_limit_portal_write_ip=1, rate_limit_portal_write_token=1):
        with client:
            first = post_with_csrf('/participant-portal/message', data={'token': 'invalid', 'body': 'hello'}, follow_redirects=False)
            assert first.status_code == 400
            blocked = post_with_csrf('/participant-portal/message', data={'token': 'invalid', 'body': 'hello'}, follow_redirects=False)
            assert blocked.status_code == 429
            assert 'Retry-After' in blocked.headers


def test_stolen_cookie_stops_working_after_admin_password_reset():
    from app.models import OrganisationMembership, OutboxEmail
    from app.security import hash_password

    researcher_email = f"{unique_value('stolen-cookie')}@example.org"
    researcher_password = 'SecurePass123!'

    with SessionLocal() as db:
        owner = db.scalar(select(User).where(User.email == 'admin@politis.local'))
        assert owner is not None
        researcher = User(
            organisation_id=owner.organisation_id,
            name='Cookie Target',
            email=researcher_email,
            password_hash=hash_password(researcher_password),
            role='researcher',
            is_active=True,
        )
        db.add(researcher)
        db.flush()
        db.add(OrganisationMembership(user_id=researcher.id, organisation_id=owner.organisation_id, role='researcher'))
        db.commit()
        db.refresh(researcher)
        researcher_id = researcher.id
        before_version = researcher.session_version

    with client:
        client.cookies.clear()
        researcher_login = login_as(researcher_email, researcher_password)
        assert researcher_login.status_code == 303
        stolen_cookie = client.cookies.get('session')
        assert stolen_cookie

        client.cookies.clear()
        owner_login = login()
        client.cookies.update(owner_login.cookies)
        assert owner_login.status_code == 303

        reset = post_with_csrf(f'/researchers/{researcher_id}/reset-password', follow_redirects=False)
        assert reset.status_code == 303

        with SessionLocal() as db:
            refreshed = db.get(User, researcher_id)
            assert refreshed is not None
            assert refreshed.session_version == before_version + 1
            reset_mail = db.scalar(
                select(OutboxEmail)
                .where(OutboxEmail.recipient == researcher_email)
                .order_by(OutboxEmail.id.desc())
            )
            assert reset_mail is not None
            assert '/reset-password?token=' in reset_mail.body

        client.cookies.clear()
        client.cookies.set('session', stolen_cookie)
        denied = client.get('/projects', follow_redirects=False)
        assert denied.status_code == 303
        assert denied.headers['location'] == '/login'


def test_logout_invalidates_existing_session_cookie():
    with SessionLocal() as db:
        before_user = db.scalar(select(User).where(User.email == 'admin@politis.local'))
        assert before_user is not None
        before_version = before_user.session_version

    with client:
        client.cookies.clear()
        login_response = login()
        client.cookies.update(login_response.cookies)
        assert login_response.status_code == 303
        stolen_cookie = client.cookies.get('session')
        assert stolen_cookie

        logout_response = post_with_csrf('/logout', follow_redirects=False)
        assert logout_response.status_code == 303

        with SessionLocal() as db:
            after_user = db.scalar(select(User).where(User.email == 'admin@politis.local'))
            assert after_user is not None
            assert after_user.session_version == before_version + 1

        client.cookies.clear()
        client.cookies.set('session', stolen_cookie)
        denied = client.get('/projects', follow_redirects=False)
        assert denied.status_code == 303
        assert denied.headers['location'] == '/login'


def test_password_reset_invalidates_existing_session_cookie():
    from app.models import OutboxEmail
    from app.security import hash_password, verify_password

    email = f"{unique_value('pwd-reset')}@example.org"
    old_password = 'SecurePass123!'
    new_password = 'SecurePass456!'

    with SessionLocal() as db:
        owner = db.scalar(select(User).where(User.email == 'admin@politis.local'))
        assert owner is not None
        user = User(
            organisation_id=owner.organisation_id,
            name='Reset Target',
            email=email,
            password_hash=hash_password(old_password),
            role='researcher',
            is_active=True,
        )
        db.add(user)
        db.commit()
        db.refresh(user)
        user_id = user.id
        before_version = user.session_version

    with client:
        client.cookies.clear()
        login_response = login_as(email, old_password)
        assert login_response.status_code == 303
        stolen_cookie = client.cookies.get('session')
        assert stolen_cookie

        forgot = post_with_csrf('/forgot-password', data={'email': email}, follow_redirects=False)
        assert forgot.status_code == 200

        with SessionLocal() as db:
            email_row = db.scalar(
                select(OutboxEmail)
                .where(OutboxEmail.recipient == email)
                .order_by(OutboxEmail.id.desc())
            )
            assert email_row is not None
            token = email_row.body.split('token=')[1].strip()

        client.get(f'/reset-password?token={token}', follow_redirects=False)
        reset = post_with_csrf('/reset-password', data={'password': new_password}, follow_redirects=False)
        assert reset.status_code == 303

        with SessionLocal() as db:
            refreshed = db.get(User, user_id)
            assert refreshed is not None
            assert refreshed.session_version == before_version + 1
            assert verify_password(new_password, refreshed.password_hash)

        client.cookies.clear()
        client.cookies.set('session', stolen_cookie)
        denied = client.get('/projects', follow_redirects=False)
        assert denied.status_code == 303
        assert denied.headers['location'] == '/login'


def test_pwa_manifest_is_valid_and_participant_focused():
    import json

    response = client.get('/static/manifest.webmanifest')

    assert response.status_code == 200
    manifest = json.loads(response.text)
    assert manifest['name'] == 'Citizen Centric Participant'
    assert manifest['start_url'] == '/participant-portal'
    assert manifest['scope'] == '/'
    assert manifest['display'] == 'standalone'
    assert manifest['icons'] == []


def test_service_worker_is_root_scoped_and_not_cached():
    response = client.get('/service-worker.js')

    assert response.status_code == 200
    assert response.headers['cache-control'] == 'no-cache'
    assert response.headers['service-worker-allowed'] == '/'
    assert 'application/javascript' in response.headers['content-type']


def test_service_worker_caches_only_explicit_public_assets():
    response = client.get('/service-worker.js')

    assert response.status_code == 200
    script = response.text

    assert 'PUBLIC_STATIC_ASSETS' in script
    assert 'citizen-centric-public-static-v3' in script
    assert '/static/offline.html' in script
    offline_html = Path('app/static/offline.html').read_text()
    assert '/static/citizen-centric-logo.png' in offline_html
    assert '/static/citizen-centric-logo.png' in script
    assert '/static/citizen-centric-footer-wordmark-v2.png' in script
    assert '/static/citizen-centric-logo-compact.png' in script
    assert 'cacheName !== CACHE_NAME' in script
    assert 'caches.delete(cacheName)' in script
    assert 'request.mode === "navigate"' in script

    sensitive_paths = [
        '/participant-portal',
        '/join-study',
        '/evidence/',
        '/api/',
        '/participants/',
        '/messages/',
    ]
    for path in sensitive_paths:
        assert path not in script


def test_offline_page_contains_no_participant_information():
    response = client.get('/static/offline.html')

    assert response.status_code == 200
    assert "You’re offline" in response.text
    assert '/static/citizen-centric-logo.png' in response.text
    assert 'alt="Citizen Centric by Politis"' in response.text
    assert 'No participant page, response, message or evidence' in response.text
    assert 'csrf_token' not in response.text
    assert 'invitation' not in response.text.lower()
    assert 'participant.name' not in response.text


def test_base_template_links_to_manifest():
    template = Path('app/templates/base.html').read_text()

    assert (
        '<link rel="manifest" href="/static/manifest.webmanifest">'
        in template
    )
    assert '<meta name="theme-color" content="#215bb3">' in template


def test_participant_templates_register_pwa_once():
    join_template = Path('app/templates/join_study.html').read_text()
    portal_template = Path('app/templates/participant_portal.html').read_text()

    script_reference = 'src="/static/participant_pwa.js"'

    assert join_template.count(script_reference) == 1
    assert portal_template.count(script_reference) == 1
    assert 'id="main-content"' in portal_template


def test_pwa_registration_uses_root_service_worker_scope():
    script = Path('app/static/participant_pwa.js').read_text()

    assert '.register("/service-worker.js", { scope: "/" })' in script
    assert 'localStorage' not in script
    assert 'sessionStorage' not in script


def test_resolve_participant_invitation_success():
    from app.main import now
    from app.models import Participant, ParticipantInvitation, Project, PublicAuthSession, Study
    from app.participant_services import resolve_participant_invitation
    from app.security import new_token, token_hash

    with SessionLocal() as db:
        user = db.scalar(select(User).order_by(User.id))
        assert user is not None

        project = db.scalar(
            select(Project)
            .where(Project.organisation_id == user.organisation_id)
            .order_by(Project.id)
        )
        if not project:
            project = Project(
                organisation_id=user.organisation_id,
                title=unique_value('Resolver project'),
                code=unique_value('resolver-project').upper(),
                description='Resolver test project',
                status='draft',
                created_by_id=user.id,
            )
            db.add(project)
            db.flush()

        study_row = db.scalar(
            select(Study)
            .where(Study.organisation_id == user.organisation_id)
            .order_by(Study.id)
        )
        if not study_row:
            study_row = Study(
                organisation_id=user.organisation_id,
                project_id=project.id,
                title=unique_value('Resolver study'),
                code=unique_value('resolver-study').upper(),
                description='Resolver test study',
                methodology='diary',
                status='draft',
                created_by_id=user.id,
            )
            db.add(study_row)
            db.flush()

        participant_row = db.scalar(
            select(Participant)
            .where(Participant.organisation_id == user.organisation_id)
            .order_by(Participant.id)
        )
        if not participant_row:
            participant_row = Participant(
                organisation_id=user.organisation_id,
                reference=unique_value('resolver-participant').upper(),
                name='Resolver Participant',
                email=f"{unique_value('resolver')}@example.org",
                status='invited',
                consent_status='pending',
                communication_preference='email',
                created_by_id=user.id,
            )
            db.add(participant_row)
            db.flush()

        invitation = ParticipantInvitation(
            organisation_id=user.organisation_id,
            participant_id=participant_row.id,
            study_id=study_row.id,
            token_hash=token_hash(new_token()),
            expires_at=now() + timedelta(days=1),
            invited_by_id=user.id,
        )
        db.add(invitation)
        db.flush()

        session_row = PublicAuthSession(
            scope='participant_portal',
            session_hash=token_hash(new_token()),
            participant_invitation_id=invitation.id,
            expires_at=now() + timedelta(hours=1),
        )
        db.add(session_row)
        db.flush()

        resolved = resolve_participant_invitation(db, session_row)
        assert resolved is not None
        assert resolved.id == invitation.id


def test_resolve_participant_invitation_missing_participant_invitation_id():
    from app.main import now
    from app.models import PublicAuthSession
    from app.participant_services import resolve_participant_invitation

    with SessionLocal() as db:
        session_row = PublicAuthSession(
            scope='participant_portal',
            session_hash='resolver-missing-id',
            participant_invitation_id=None,
            expires_at=now() + timedelta(hours=1),
        )
        assert resolve_participant_invitation(db, session_row) is None


def test_resolve_participant_invitation_missing_invitation_record():
    from app.main import now
    from app.models import PublicAuthSession
    from app.participant_services import resolve_participant_invitation

    with SessionLocal() as db:
        session_row = PublicAuthSession(
            scope='participant_portal',
            session_hash='resolver-missing-invitation',
            participant_invitation_id=999999999,
            expires_at=now() + timedelta(hours=1),
        )
        assert resolve_participant_invitation(db, session_row) is None


def test_resolve_participant_invitation_does_not_validate_auth_or_scope():
    from app.main import now
    from app.models import ParticipantInvitation, PublicAuthSession
    from app.participant_services import resolve_participant_invitation

    with SessionLocal() as db:
        invitation = db.scalar(
            select(ParticipantInvitation).order_by(ParticipantInvitation.id.desc())
        )
        assert invitation is not None

        session_row = PublicAuthSession(
            scope='unrelated_scope',
            session_hash='resolver-no-auth-check',
            participant_invitation_id=invitation.id,
            expires_at=now() - timedelta(hours=1),
            revoked_at=now(),
        )

        resolved = resolve_participant_invitation(db, session_row)
        assert resolved is not None
        assert resolved.id == invitation.id


def test_invitation_service_token_hash_lookup_success_and_no_match():
    from app.main import now
    from app.models import Participant, ParticipantInvitation, Study
    from app.participant_services import resolve_invitation_by_token
    from app.security import new_token, token_hash

    with SessionLocal() as db:
        user = db.scalar(select(User).order_by(User.id))
        assert user is not None

        participant_row = db.scalar(
            select(Participant)
            .where(Participant.organisation_id == user.organisation_id)
            .order_by(Participant.id)
        )
        assert participant_row is not None

        study_row = db.scalar(
            select(Study)
            .where(Study.organisation_id == user.organisation_id)
            .order_by(Study.id)
        )
        assert study_row is not None

        raw_token = new_token()
        invitation = ParticipantInvitation(
            organisation_id=user.organisation_id,
            participant_id=participant_row.id,
            study_id=study_row.id,
            token_hash=token_hash(raw_token),
            expires_at=now() + timedelta(days=1),
            invited_by_id=user.id,
        )
        db.add(invitation)
        db.flush()

        resolved = resolve_invitation_by_token(db, raw_token)
        assert resolved is not None
        assert resolved.id == invitation.id

        assert resolve_invitation_by_token(db, new_token()) is None


def test_invitation_service_live_lookup_excludes_accepted_revoked_and_expired():
    from app.main import now
    from app.models import Participant, ParticipantInvitation, Study
    from app.participant_services import find_live_unaccepted_invitation
    from app.security import new_token, token_hash

    with SessionLocal() as db:
        user = db.scalar(select(User).order_by(User.id))
        assert user is not None

        study_row = db.scalar(
            select(Study)
            .where(Study.organisation_id == user.organisation_id)
            .order_by(Study.id)
        )
        assert study_row is not None

        def make_participant(suffix: str) -> Participant:
            participant_row = Participant(
                organisation_id=user.organisation_id,
                reference=unique_value(f'INV-{suffix}').upper(),
                name=f'Invitation {suffix}',
                email=f"{unique_value(f'inv-{suffix}')}@example.org",
                status='prospective',
                consent_status='pending',
                communication_preference='email',
                created_by_id=user.id,
            )
            db.add(participant_row)
            db.flush()
            return participant_row

        live_participant = make_participant('live')
        live_invitation = ParticipantInvitation(
            organisation_id=user.organisation_id,
            participant_id=live_participant.id,
            study_id=study_row.id,
            token_hash=token_hash(new_token()),
            expires_at=now() + timedelta(days=2),
            invited_by_id=user.id,
        )
        db.add(live_invitation)
        db.flush()

        accepted_participant = make_participant('accepted')
        db.add(
            ParticipantInvitation(
                organisation_id=user.organisation_id,
                participant_id=accepted_participant.id,
                study_id=study_row.id,
                token_hash=token_hash(new_token()),
                expires_at=now() + timedelta(days=2),
                accepted_at=now(),
                invited_by_id=user.id,
            )
        )

        revoked_participant = make_participant('revoked')
        db.add(
            ParticipantInvitation(
                organisation_id=user.organisation_id,
                participant_id=revoked_participant.id,
                study_id=study_row.id,
                token_hash=token_hash(new_token()),
                expires_at=now() + timedelta(days=2),
                revoked_at=now(),
                invited_by_id=user.id,
            )
        )

        expired_participant = make_participant('expired')
        db.add(
            ParticipantInvitation(
                organisation_id=user.organisation_id,
                participant_id=expired_participant.id,
                study_id=study_row.id,
                token_hash=token_hash(new_token()),
                expires_at=now() - timedelta(minutes=1),
                invited_by_id=user.id,
            )
        )
        db.flush()

        assert (
            find_live_unaccepted_invitation(db, study_row.id, live_participant.id, now()).id
            == live_invitation.id
        )
        assert (
            find_live_unaccepted_invitation(db, study_row.id, accepted_participant.id, now())
            is None
        )
        assert (
            find_live_unaccepted_invitation(db, study_row.id, revoked_participant.id, now())
            is None
        )
        assert (
            find_live_unaccepted_invitation(db, study_row.id, expired_participant.id, now())
            is None
        )


def test_invitation_service_org_scoped_lookup_blocks_other_organisation():
    from app.main import now
    from app.models import Organisation, Participant, ParticipantInvitation, Study
    from app.participant_services import resolve_org_scoped_invitation
    from app.security import new_token, token_hash

    with SessionLocal() as db:
        owner = db.scalar(select(User).where(User.email == 'admin@politis.local'))
        assert owner is not None

        study_row = db.scalar(
            select(Study)
            .where(Study.organisation_id == owner.organisation_id)
            .order_by(Study.id)
        )
        participant_row = db.scalar(
            select(Participant)
            .where(Participant.organisation_id == owner.organisation_id)
            .order_by(Participant.id)
        )
        assert study_row is not None
        assert participant_row is not None

        invitation = ParticipantInvitation(
            organisation_id=owner.organisation_id,
            participant_id=participant_row.id,
            study_id=study_row.id,
            token_hash=token_hash(new_token()),
            expires_at=now() + timedelta(days=1),
            invited_by_id=owner.id,
        )
        db.add(invitation)
        db.flush()

        other_org = Organisation(
            name=unique_value('Invitation scope org'),
            slug=unique_value('invitation-scope-org').lower(),
        )
        db.add(other_org)
        db.flush()

        assert resolve_org_scoped_invitation(db, owner.organisation_id, invitation.id) is not None
        assert resolve_org_scoped_invitation(db, other_org.id, invitation.id) is None


def test_invitation_service_mark_revoked_sets_timestamp():
    from app.main import now
    from app.models import Participant, ParticipantInvitation, Study
    from app.participant_services import mark_invitation_revoked
    from app.security import new_token, token_hash

    with SessionLocal() as db:
        user = db.scalar(select(User).order_by(User.id))
        assert user is not None

        study_row = db.scalar(
            select(Study)
            .where(Study.organisation_id == user.organisation_id)
            .order_by(Study.id)
        )
        participant_row = db.scalar(
            select(Participant)
            .where(Participant.organisation_id == user.organisation_id)
            .order_by(Participant.id)
        )
        assert study_row is not None
        assert participant_row is not None

        invitation = ParticipantInvitation(
            organisation_id=user.organisation_id,
            participant_id=participant_row.id,
            study_id=study_row.id,
            token_hash=token_hash(new_token()),
            expires_at=now() + timedelta(days=1),
            invited_by_id=user.id,
        )
        db.add(invitation)
        db.flush()

        revoked_at = now()
        mark_invitation_revoked(invitation, revoked_at)
        assert invitation.revoked_at == revoked_at


def test_invitation_routes_preserve_invite_revoke_resend_behaviour():
    from app.models import ParticipantInvitation

    with client:
        auth()
        participant_response = post_with_csrf(
            '/participants',
            data={
                'reference': unique_value('ROUTE-P').upper(),
                'name': 'Route Behaviour Participant',
                'email': f"{unique_value('route-behaviour')}@example.org",
                'phone': '',
                'status_value': 'prospective',
                'consent_status': 'pending',
                'communication_preference': 'email',
                'tags': '',
                'notes': '',
            },
            follow_redirects=False,
        )
        assert participant_response.status_code == 303
        participant_id = int(participant_response.headers['location'].rsplit('/', 1)[-1])

        studies_page = client.get('/studies')
        study_id = int(studies_page.text.split('/studies/')[1].split('"')[0])

        enrol = post_with_csrf(
            f'/studies/{study_id}/enrol',
            data={'participant_id': participant_id},
            follow_redirects=False,
        )
        assert enrol.status_code == 303

        first_invite = post_with_csrf(
            f'/studies/{study_id}/invite/{participant_id}',
            follow_redirects=False,
        )
        assert first_invite.status_code == 303

        duplicate_invite = post_with_csrf(
            f'/studies/{study_id}/invite/{participant_id}',
            follow_redirects=False,
        )
        assert duplicate_invite.status_code == 400
        assert 'already has a live invitation for this study' in duplicate_invite.text

        with SessionLocal() as db:
            active_invitation = db.scalar(
                select(ParticipantInvitation)
                .where(
                    ParticipantInvitation.study_id == study_id,
                    ParticipantInvitation.participant_id == participant_id,
                    ParticipantInvitation.revoked_at.is_(None),
                )
                .order_by(ParticipantInvitation.id.desc())
            )
            assert active_invitation is not None
            invitation_id = active_invitation.id

        revoke = post_with_csrf(
            f'/participant-invitations/{invitation_id}/revoke',
            follow_redirects=False,
        )
        assert revoke.status_code == 303

        resend = post_with_csrf(
            f'/participant-invitations/{invitation_id}/resend',
            follow_redirects=False,
        )
        assert resend.status_code == 303

        with SessionLocal() as db:
            invitations = db.scalars(
                select(ParticipantInvitation)
                .where(
                    ParticipantInvitation.study_id == study_id,
                    ParticipantInvitation.participant_id == participant_id,
                )
                .order_by(ParticipantInvitation.id.asc())
            ).all()
            assert len(invitations) >= 2
            assert invitations[-1].id != invitation_id
            assert invitations[-1].revoked_at is None


def test_normal_invite_rejects_a_second_invitation_after_the_first_is_accepted():
    """Regression for the production 409: accepted invitations remain live."""
    from app.models import ParticipantInvitation

    with client:
        auth()
        created = post_with_csrf(
            '/participants',
            data={
                'reference': unique_value('ACCEPTED-INVITE').upper(),
                'name': 'Accepted invitation participant',
                'email': f"{unique_value('accepted-invite')}@example.org",
                'phone': '',
                'status_value': 'prospective',
                'consent_status': 'pending',
                'communication_preference': 'email',
                'tags': '',
                'notes': '',
            },
            follow_redirects=False,
        )
        participant_id = int(created.headers['location'].rsplit('/', 1)[-1])
        study_id = int(client.get('/studies').text.split('/studies/')[1].split('"')[0])
        assert post_with_csrf(
            f'/studies/{study_id}/enrol',
            data={'participant_id': participant_id},
            follow_redirects=False,
        ).status_code == 303
        assert post_with_csrf(
            f'/studies/{study_id}/invite/{participant_id}',
            follow_redirects=False,
        ).status_code == 303

        with SessionLocal() as db:
            first = db.scalar(
                select(ParticipantInvitation).where(
                    ParticipantInvitation.study_id == study_id,
                    ParticipantInvitation.participant_id == participant_id,
                )
            )
            assert first is not None
            first.accepted_at = now()
            db.commit()

        blocked = post_with_csrf(
            f'/studies/{study_id}/invite/{participant_id}',
            follow_redirects=False,
        )
        assert blocked.status_code == 400
        assert 'already has a live invitation for this study' in blocked.text
        with SessionLocal() as db:
            assert db.scalar(
                select(func.count(ParticipantInvitation.id)).where(
                    ParticipantInvitation.study_id == study_id,
                    ParticipantInvitation.participant_id == participant_id,
                )
            ) == 1


def test_invitation_service_enforces_one_live_invitation_but_allows_safe_scopes():
    from app.models import Participant, Project, Study
    from app.participant_services import (
        LiveParticipantInvitationConflict,
        create_participant_invitation,
        mark_invitation_revoked,
    )

    with SessionLocal() as db:
        owner = db.scalar(select(User).where(User.email == 'admin@politis.local'))
        assert owner is not None
        first_study = db.scalar(select(Study).where(Study.organisation_id == owner.organisation_id))
        assert first_study is not None
        first_participant = Participant(
            organisation_id=owner.organisation_id,
            reference=unique_value('INV-SCOPE').upper(),
            name='Invitation scope participant',
            email=f"{unique_value('inv-scope')}@example.org",
            status='prospective',
            consent_status='pending',
            communication_preference='email',
            created_by_id=owner.id,
        )
        second_participant = Participant(
            organisation_id=owner.organisation_id,
            reference=unique_value('INV-SCOPE-2').upper(),
            name='Second invitation scope participant',
            email=f"{unique_value('inv-scope-2')}@example.org",
            status='prospective',
            consent_status='pending',
            communication_preference='email',
            created_by_id=owner.id,
        )
        project = db.scalar(select(Project).where(Project.organisation_id == owner.organisation_id))
        assert project is not None
        second_study = Study(
            organisation_id=owner.organisation_id,
            project_id=project.id,
            title=unique_value('Second invitation scope study'),
            code=unique_value('INV-SCOPE-STUDY').upper(),
            description='',
            methodology='diary',
            status='recruiting',
            created_by_id=owner.id,
        )
        db.add_all([first_participant, second_participant, second_study])
        db.flush()
        first, _ = create_participant_invitation(
            db, owner.organisation_id, first_participant.id, first_study.id,
            owner.id, now() + timedelta(days=1),
        )
        with pytest.raises(LiveParticipantInvitationConflict):
            create_participant_invitation(
                db, owner.organisation_id, first_participant.id, first_study.id,
                owner.id, now() + timedelta(days=1),
            )
        mark_invitation_revoked(first, now())
        replacement, _ = create_participant_invitation(
            db, owner.organisation_id, first_participant.id, first_study.id,
            owner.id, now() + timedelta(days=1),
        )
        assert replacement.id != first.id
        different_study, _ = create_participant_invitation(
            db, owner.organisation_id, first_participant.id, second_study.id,
            owner.id, now() + timedelta(days=1),
        )
        different_participant, _ = create_participant_invitation(
            db, owner.organisation_id, second_participant.id, first_study.id,
            owner.id, now() + timedelta(days=1),
        )
        assert different_study.study_id == second_study.id
        assert different_participant.participant_id == second_participant.id
        db.commit()


def test_participant_invitation_scope_lock_compiles_to_a_postgresql_row_lock():
    from sqlalchemy.dialects import postgresql
    from app.participant_services import participant_invitation_scope_lock_statement

    statement = participant_invitation_scope_lock_statement(
        organisation_id=41,
        participant_id=99,
    )
    assert 'FOR UPDATE' in str(statement.compile(dialect=postgresql.dialect()))


def _create_duplicate_live_accepted_invitations_for_platform_review():
    from app.models import Participant, ParticipantInvitation, Study, StudyEnrolment
    from app.security import new_token, token_hash

    with SessionLocal() as db:
        administrator = db.scalar(select(User).where(User.email == 'admin@politis.local'))
        assert administrator is not None
        study_row = db.scalar(select(Study).where(Study.organisation_id == administrator.organisation_id))
        assert study_row is not None
        participant_row = Participant(
            organisation_id=administrator.organisation_id,
            reference=unique_value('DUP-INV').upper(),
            name='Duplicate invitation participant',
            email=f"{unique_value('duplicate-invitation')}@example.org",
            status='active',
            consent_status='granted',
            communication_preference='email',
            created_by_id=administrator.id,
        )
        db.add(participant_row)
        db.flush()
        db.add(StudyEnrolment(
            organisation_id=administrator.organisation_id,
            study_id=study_row.id,
            participant_id=participant_row.id,
            status='enrolled',
        ))
        invitations = []
        for _ in range(2):
            invitation = ParticipantInvitation(
                organisation_id=administrator.organisation_id,
                participant_id=participant_row.id,
                study_id=study_row.id,
                token_hash=token_hash(new_token()),
                expires_at=now() + timedelta(days=1),
                accepted_at=now(),
                invited_by_id=administrator.id,
            )
            db.add(invitation)
            invitations.append(invitation)
        db.commit()
        return (
            administrator.organisation_id,
            participant_row.id,
            study_row.id,
            [invitation.id for invitation in invitations],
        )


def test_platform_admin_can_review_and_explicitly_remediate_duplicate_invitations():
    from app.models import AuditEvent, ParticipantInvitation

    organisation_id, participant_id, study_id, invitation_ids = (
        _create_duplicate_live_accepted_invitations_for_platform_review()
    )
    with client:
        with SessionLocal() as db:
            administrator = db.scalar(select(User).where(User.email == 'admin@politis.local'))
            assert administrator is not None
            administrator.is_platform_admin = False
            db.commit()
        client.cookies.clear()
        auth()
        assert client.get('/admin/participant-invitation-integrity', follow_redirects=False).status_code == 404
        with SessionLocal() as db:
            administrator = db.scalar(select(User).where(User.email == 'admin@politis.local'))
            assert administrator is not None
            administrator.is_platform_admin = True
            db.commit()
        client.cookies.clear()
        auth()
        listing = client.get('/admin/participant-invitation-integrity')
        assert listing.status_code == 200
        assert str(participant_id) in listing.text
        assert f'/admin/participant-invitation-integrity/{organisation_id}/{participant_id}/{study_id}' in listing.text
        review = client.get(
            f'/admin/participant-invitation-integrity/{organisation_id}/{participant_id}/{study_id}'
        )
        assert review.status_code == 200
        assert all(str(invitation_id) in review.text for invitation_id in invitation_ids)
        assert 'duplicate-invitation' not in review.text
        fingerprint = re.search(r'name="review_fingerprint" value="([a-f0-9]+)"', review.text)
        assert fingerprint is not None
        response = post_with_csrf(
            f'/admin/participant-invitation-integrity/{organisation_id}/{participant_id}/{study_id}/resolve',
            data={
                'retained_invitation_id': invitation_ids[0],
                'review_fingerprint': fingerprint.group(1),
                'confirm_revoke': 'true',
            },
            follow_redirects=False,
        )
        assert response.status_code == 303
        with SessionLocal() as db:
            invitations = db.scalars(
                select(ParticipantInvitation).where(ParticipantInvitation.id.in_(invitation_ids))
            ).all()
            retained = next(row for row in invitations if row.id == invitation_ids[0])
            revoked = next(row for row in invitations if row.id != invitation_ids[0])
            assert retained.revoked_at is None
            assert revoked.revoked_at is not None
            assert db.scalar(select(func.count(AuditEvent.id)).where(
                AuditEvent.action == 'platform_admin.participant_invitation_duplicates_remediated',
                AuditEvent.actor_user_id.is_not(None),
            )) >= 1


def test_participant_invitation_integrity_is_not_available_to_customer_roles_or_anonymous():
    from app.models import OrganisationMembership
    from app.security import hash_password

    credentials = []
    with SessionLocal() as db:
        organisation_id = db.scalar(select(User.organisation_id).where(User.email == 'admin@politis.local'))
        assert organisation_id is not None
        for role in ('owner', 'admin', 'researcher'):
            email = f"{unique_value(f'integrity-{role}')}@example.org"
            user = User(
                organisation_id=organisation_id,
                name=f'Integrity {role}',
                email=email,
                password_hash=hash_password('CustomerPass123!'),
                role=role,
                is_platform_admin=False,
            )
            db.add(user)
            db.flush()
            db.add(OrganisationMembership(
                user_id=user.id,
                organisation_id=organisation_id,
                role=role,
            ))
            credentials.append((email, 'CustomerPass123!'))
        db.commit()

    with client:
        client.cookies.clear()
        assert client.get('/admin/participant-invitation-integrity', follow_redirects=False).status_code == 303
        for email, password in credentials:
            client.cookies.clear()
            assert login_as(email, password).status_code == 303
            assert client.get('/admin/participant-invitation-integrity', follow_redirects=False).status_code == 404


def test_platform_invitation_remediation_rejects_missing_csrf_stale_reviews_and_unrelated_ids():
    from app.models import ParticipantInvitation

    organisation_id, participant_id, study_id, invitation_ids = (
        _create_duplicate_live_accepted_invitations_for_platform_review()
    )
    with client:
        with SessionLocal() as db:
            administrator = db.scalar(select(User).where(User.email == 'admin@politis.local'))
            assert administrator is not None
            administrator.is_platform_admin = True
            db.commit()
        client.cookies.clear()
        auth()
        review_url = f'/admin/participant-invitation-integrity/{organisation_id}/{participant_id}/{study_id}'
        review = client.get(review_url)
        fingerprint = re.search(r'name="review_fingerprint" value="([a-f0-9]+)"', review.text)
        assert fingerprint is not None
        resolve_url = f'{review_url}/resolve'
        denied = client.post(resolve_url, data={
            'csrf_token': 'invalid',
            'retained_invitation_id': invitation_ids[0],
            'review_fingerprint': fingerprint.group(1),
            'confirm_revoke': 'true',
        })
        assert denied.status_code == 403
        with SessionLocal() as db:
            invitation = db.get(ParticipantInvitation, invitation_ids[1])
            assert invitation is not None
            invitation.expires_at = now() + timedelta(days=2)
            db.commit()
        stale = post_with_csrf(resolve_url, data={
            'retained_invitation_id': invitation_ids[0],
            'review_fingerprint': fingerprint.group(1),
            'confirm_revoke': 'true',
        }, follow_redirects=False)
        assert stale.status_code == 409
        fresh_review = client.get(review_url)
        fresh_fingerprint = re.search(r'name="review_fingerprint" value="([a-f0-9]+)"', fresh_review.text)
        assert fresh_fingerprint is not None
        unrelated = post_with_csrf(resolve_url, data={
            'retained_invitation_id': invitation_ids[0] + 999999,
            'review_fingerprint': fresh_fingerprint.group(1),
            'confirm_revoke': 'true',
        }, follow_redirects=False)
        assert unrelated.status_code == 404
        with SessionLocal() as db:
            assert all(
                row.revoked_at is None
                for row in db.scalars(select(ParticipantInvitation).where(ParticipantInvitation.id.in_(invitation_ids)))
            )


def test_grant_participant_consent_sets_accepted_at_when_absent():
    from app.main import now
    from app.models import Participant, ParticipantInvitation, Study
    from app.participant_services import grant_participant_consent
    from app.security import new_token, token_hash

    with SessionLocal() as db:
        user = db.scalar(select(User).order_by(User.id))
        assert user is not None

        participant_row = Participant(
            organisation_id=user.organisation_id,
            reference=unique_value('CONSENT-SET').upper(),
            name='Consent Set',
            email=f"{unique_value('consent-set')}@example.org",
            status='prospective',
            consent_status='pending',
            communication_preference='email',
            created_by_id=user.id,
        )
        db.add(participant_row)
        db.flush()

        study_row = db.scalar(
            select(Study)
            .where(Study.organisation_id == user.organisation_id)
            .order_by(Study.id)
        )
        assert study_row is not None

        invitation = ParticipantInvitation(
            organisation_id=user.organisation_id,
            participant_id=participant_row.id,
            study_id=study_row.id,
            token_hash=token_hash(new_token()),
            expires_at=now() + timedelta(days=1),
            invited_by_id=user.id,
            accepted_at=None,
        )
        db.add(invitation)
        db.flush()

        accepted_at = now()
        grant_participant_consent(invitation, participant_row, accepted_at)

        assert invitation.accepted_at == accepted_at


def test_grant_participant_consent_preserves_existing_accepted_at():
    from app.main import now
    from app.models import Participant, ParticipantInvitation, Study
    from app.participant_services import grant_participant_consent
    from app.security import new_token, token_hash

    with SessionLocal() as db:
        user = db.scalar(select(User).order_by(User.id))
        assert user is not None

        participant_row = Participant(
            organisation_id=user.organisation_id,
            reference=unique_value('CONSENT-PRESERVE').upper(),
            name='Consent Preserve',
            email=f"{unique_value('consent-preserve')}@example.org",
            status='invited',
            consent_status='pending',
            communication_preference='email',
            created_by_id=user.id,
        )
        db.add(participant_row)
        db.flush()

        study_row = db.scalar(
            select(Study)
            .where(Study.organisation_id == user.organisation_id)
            .order_by(Study.id)
        )
        assert study_row is not None

        existing_accepted_at = now() - timedelta(hours=2)
        invitation = ParticipantInvitation(
            organisation_id=user.organisation_id,
            participant_id=participant_row.id,
            study_id=study_row.id,
            token_hash=token_hash(new_token()),
            expires_at=now() + timedelta(days=1),
            invited_by_id=user.id,
            accepted_at=existing_accepted_at,
        )
        db.add(invitation)
        db.flush()

        grant_participant_consent(invitation, participant_row, now())

        assert invitation.accepted_at == existing_accepted_at


def test_grant_participant_consent_sets_active_and_granted_statuses():
    from app.main import now
    from app.models import Participant, ParticipantInvitation, Study
    from app.participant_services import grant_participant_consent
    from app.security import new_token, token_hash

    with SessionLocal() as db:
        user = db.scalar(select(User).order_by(User.id))
        assert user is not None

        participant_row = Participant(
            organisation_id=user.organisation_id,
            reference=unique_value('CONSENT-STATUS').upper(),
            name='Consent Status',
            email=f"{unique_value('consent-status')}@example.org",
            status='prospective',
            consent_status='pending',
            communication_preference='email',
            created_by_id=user.id,
        )
        db.add(participant_row)
        db.flush()

        study_row = db.scalar(
            select(Study)
            .where(Study.organisation_id == user.organisation_id)
            .order_by(Study.id)
        )
        assert study_row is not None

        invitation = ParticipantInvitation(
            organisation_id=user.organisation_id,
            participant_id=participant_row.id,
            study_id=study_row.id,
            token_hash=token_hash(new_token()),
            expires_at=now() + timedelta(days=1),
            invited_by_id=user.id,
        )
        db.add(invitation)
        db.flush()

        grant_participant_consent(invitation, participant_row, now())

        assert participant_row.status == 'active'
        assert participant_row.consent_status == 'granted'


def test_grant_participant_consent_performs_no_commit_by_itself():
    from app.main import now
    from app.models import Participant, ParticipantInvitation, Study
    from app.participant_services import grant_participant_consent
    from app.security import new_token, token_hash

    with SessionLocal() as db:
        user = db.scalar(select(User).order_by(User.id))
        assert user is not None

        participant_row = Participant(
            organisation_id=user.organisation_id,
            reference=unique_value('CONSENT-NOCOMMIT').upper(),
            name='Consent No Commit',
            email=f"{unique_value('consent-nocommit')}@example.org",
            status='prospective',
            consent_status='pending',
            communication_preference='email',
            created_by_id=user.id,
        )
        db.add(participant_row)
        db.flush()

        study_row = db.scalar(
            select(Study)
            .where(Study.organisation_id == user.organisation_id)
            .order_by(Study.id)
        )
        assert study_row is not None

        invitation = ParticipantInvitation(
            organisation_id=user.organisation_id,
            participant_id=participant_row.id,
            study_id=study_row.id,
            token_hash=token_hash(new_token()),
            expires_at=now() + timedelta(days=1),
            invited_by_id=user.id,
        )
        db.add(invitation)
        db.commit()
        participant_id = participant_row.id
        invitation_id = invitation.id

    with SessionLocal() as db:
        invitation = db.get(ParticipantInvitation, invitation_id)
        participant_row = db.get(Participant, participant_id)
        assert invitation is not None
        assert participant_row is not None
        grant_participant_consent(invitation, participant_row, now())
        db.rollback()

    with SessionLocal() as db:
        invitation = db.get(ParticipantInvitation, invitation_id)
        participant_row = db.get(Participant, participant_id)
        assert invitation is not None
        assert participant_row is not None
        assert invitation.accepted_at is None
        assert participant_row.status == 'prospective'
        assert participant_row.consent_status == 'pending'


def test_join_study_post_preserves_consent_rejection_and_acceptance_flow():
    from app.models import AuditEvent, OutboxEmail, Participant, ParticipantInvitation
    from app.security import token_hash

    with client:
        auth()
        p = post_with_csrf(
            '/participants',
            data={
                'reference': unique_value('CONSENT-ROUTE').upper(),
                'name': 'Consent Route Participant',
                'email': f"{unique_value('consent-route')}@example.org",
                'phone': '',
                'status_value': 'prospective',
                'consent_status': 'pending',
                'communication_preference': 'email',
                'tags': '',
                'notes': '',
            },
            follow_redirects=False,
        )
        assert p.status_code == 303
        participant_id = int(p.headers['location'].rsplit('/', 1)[-1])

        studies_page = client.get('/studies')
        study_id = int(studies_page.text.split('/studies/')[1].split('"')[0])

        post_with_csrf(
            f'/studies/{study_id}/enrol',
            data={'participant_id': participant_id},
            follow_redirects=False,
        )
        post_with_csrf(
            f'/studies/{study_id}/invite/{participant_id}',
            follow_redirects=False,
        )

        with SessionLocal() as db:
            email = db.scalar(
                select(OutboxEmail)
                .where(OutboxEmail.recipient.like('%consent-route%@example.org'))
                .order_by(OutboxEmail.id.desc())
            )
            assert email is not None
            token = email.body.split('token=')[1].strip()

        exchange = client.get(f'/join-study?token={token}', follow_redirects=False)
        assert exchange.status_code == 303

        rejected = post_with_csrf('/join-study', data={'consent': ''}, follow_redirects=False)
        assert rejected.status_code == 400
        assert 'Consent is required.' in rejected.text

        accepted = post_with_csrf('/join-study', data={'consent': 'true'}, follow_redirects=False)
        assert accepted.status_code == 303
        assert accepted.headers['location'] == '/participant-portal'

        with SessionLocal() as db:
            invitation = db.scalar(
                select(ParticipantInvitation)
                .where(ParticipantInvitation.token_hash == token_hash(token))
            )
            participant_row = db.get(Participant, participant_id)
            assert invitation is not None
            assert participant_row is not None
            assert invitation.accepted_at is not None
            assert participant_row.status == 'active'
            assert participant_row.consent_status == 'granted'
            audit_event = db.scalar(
                select(AuditEvent)
                .where(
                    AuditEvent.action == 'participant.invitation_accepted',
                    AuditEvent.organisation_id == invitation.organisation_id,
                    AuditEvent.actor_user_id.is_(None),
                    AuditEvent.entity_type == 'participant',
                    AuditEvent.entity_id == str(participant_id),
                )
                .order_by(AuditEvent.id.desc())
            )
            assert audit_event is not None


def test_response_service_lookup_success_and_no_match():
    from app.models import Activity, ActivityResponse, Participant
    from app.participant_services import resolve_activity_response

    with SessionLocal() as db:
        activity_row = db.scalar(select(Activity).order_by(Activity.id.asc()))
        assert activity_row is not None
        actor = db.scalar(
            select(User)
            .where(User.organisation_id == activity_row.organisation_id)
            .order_by(User.id.asc())
        )
        assert actor is not None

        participant_row = Participant(
            organisation_id=activity_row.organisation_id,
            reference=unique_value('RESP-LOOKUP').upper(),
            name='Response Lookup',
            email=f"{unique_value('response-lookup')}@example.org",
            status='active',
            consent_status='granted',
            communication_preference='email',
            created_by_id=actor.id,
        )
        db.add(participant_row)
        db.flush()

        response = ActivityResponse(
            organisation_id=activity_row.organisation_id,
            study_id=activity_row.study_id,
            activity_id=activity_row.id,
            participant_id=participant_row.id,
            value_json='{}',
            status='draft',
        )
        db.add(response)
        db.flush()

        found = resolve_activity_response(db, activity_row.id, participant_row.id)
        assert found is not None
        assert found.id == response.id

        assert resolve_activity_response(db, activity_row.id, participant_row.id + 999999) is None


def test_response_service_create_sets_foreign_keys():
    from app.models import Activity, Participant
    from app.participant_services import resolve_or_create_activity_response

    with SessionLocal() as db:
        activity_row = db.scalar(select(Activity).order_by(Activity.id.asc()))
        assert activity_row is not None
        actor = db.scalar(
            select(User)
            .where(User.organisation_id == activity_row.organisation_id)
            .order_by(User.id.asc())
        )
        assert actor is not None

        participant_row = Participant(
            organisation_id=activity_row.organisation_id,
            reference=unique_value('RESP-CREATE').upper(),
            name='Response Create',
            email=f"{unique_value('response-create')}@example.org",
            status='active',
            consent_status='granted',
            communication_preference='email',
            created_by_id=actor.id,
        )
        db.add(participant_row)
        db.flush()

        response = resolve_or_create_activity_response(
            db,
            organisation_id=activity_row.organisation_id,
            study_id=activity_row.study_id,
            activity_id=activity_row.id,
            participant_id=participant_row.id,
        )

        assert response.organisation_id == activity_row.organisation_id
        assert response.study_id == activity_row.study_id
        assert response.activity_id == activity_row.id
        assert response.participant_id == participant_row.id


def test_response_service_payload_serialization_shape_is_unchanged():
    from app.participant_services import serialise_response_payload

    value, choice_list = serialise_response_payload('final answer', '  one |two| | three  ')

    assert choice_list == ['one', 'two', 'three']
    assert value == {'answer': 'final answer', 'choices': ['one', 'two', 'three']}


def test_response_service_apply_action_draft_and_submit_status_and_submitted_at():
    from app.main import now
    from app.models import Activity, ActivityResponse, Participant
    from app.participant_services import apply_response_action

    with SessionLocal() as db:
        activity_row = db.scalar(select(Activity).order_by(Activity.id.asc()))
        assert activity_row is not None
        actor = db.scalar(
            select(User)
            .where(User.organisation_id == activity_row.organisation_id)
            .order_by(User.id.asc())
        )
        assert actor is not None

        participant_row = Participant(
            organisation_id=activity_row.organisation_id,
            reference=unique_value('RESP-ACTION').upper(),
            name='Response Action',
            email=f"{unique_value('response-action')}@example.org",
            status='active',
            consent_status='granted',
            communication_preference='email',
            created_by_id=actor.id,
        )
        db.add(participant_row)
        db.flush()

        response = ActivityResponse(
            organisation_id=activity_row.organisation_id,
            study_id=activity_row.study_id,
            activity_id=activity_row.id,
            participant_id=participant_row.id,
            value_json='{}',
            status='draft',
        )
        db.add(response)
        db.flush()

        apply_response_action(response, {'answer': 'draft', 'choices': []}, 'draft', now())
        assert response.status == 'draft'
        assert response.submitted_at is None

        submitted_at = now()
        apply_response_action(response, {'answer': 'submit', 'choices': ['a']}, 'submit', submitted_at)
        assert response.status == 'submitted'
        assert response.submitted_at == submitted_at


def test_response_service_submit_overwrites_existing_submitted_at_current_behavior():
    from app.main import now
    from app.models import Activity, ActivityResponse, Participant
    from app.participant_services import apply_response_action

    with SessionLocal() as db:
        activity_row = db.scalar(select(Activity).order_by(Activity.id.asc()))
        assert activity_row is not None
        actor = db.scalar(
            select(User)
            .where(User.organisation_id == activity_row.organisation_id)
            .order_by(User.id.asc())
        )
        assert actor is not None

        participant_row = Participant(
            organisation_id=activity_row.organisation_id,
            reference=unique_value('RESP-TIMESTAMP').upper(),
            name='Response Timestamp',
            email=f"{unique_value('response-timestamp')}@example.org",
            status='active',
            consent_status='granted',
            communication_preference='email',
            created_by_id=actor.id,
        )
        db.add(participant_row)
        db.flush()

        old_submitted_at = now() - timedelta(hours=6)
        response = ActivityResponse(
            organisation_id=activity_row.organisation_id,
            study_id=activity_row.study_id,
            activity_id=activity_row.id,
            participant_id=participant_row.id,
            value_json='{}',
            status='submitted',
            submitted_at=old_submitted_at,
        )
        db.add(response)
        db.flush()

        new_submitted_at = now()
        apply_response_action(response, {'answer': 'new', 'choices': []}, 'submit', new_submitted_at)
        assert response.submitted_at == new_submitted_at
        assert response.submitted_at != old_submitted_at


def test_response_service_helpers_do_not_commit():
    from app.main import now
    from app.models import Activity, ActivityResponse, Participant
    from app.participant_services import apply_response_action, resolve_or_create_activity_response

    with SessionLocal() as db:
        activity_row = db.scalar(select(Activity).order_by(Activity.id.asc()))
        assert activity_row is not None
        actor = db.scalar(
            select(User)
            .where(User.organisation_id == activity_row.organisation_id)
            .order_by(User.id.asc())
        )
        assert actor is not None

        participant_row = Participant(
            organisation_id=activity_row.organisation_id,
            reference=unique_value('RESP-NOCOMMIT').upper(),
            name='Response No Commit',
            email=f"{unique_value('response-no-commit')}@example.org",
            status='active',
            consent_status='granted',
            communication_preference='email',
            created_by_id=actor.id,
        )
        db.add(participant_row)
        db.commit()
        participant_id = participant_row.id
        activity_id = activity_row.id

    with SessionLocal() as db:
        activity_row = db.get(Activity, activity_id)
        assert activity_row is not None
        response = resolve_or_create_activity_response(
            db,
            organisation_id=activity_row.organisation_id,
            study_id=activity_row.study_id,
            activity_id=activity_row.id,
            participant_id=participant_id,
        )
        apply_response_action(response, {'answer': 'temp', 'choices': []}, 'submit', now())
        db.rollback()

    with SessionLocal() as db:
        response = db.scalar(
            select(ActivityResponse).where(
                ActivityResponse.activity_id == activity_id,
                ActivityResponse.participant_id == participant_id,
            )
        )
        assert response is None


def test_participant_portal_route_preserves_draft_then_submit_response_behavior():
    from app.models import Activity, ActivityResponse, OutboxEmail

    with client:
        auth()
        participant_created = post_with_csrf(
            '/participants',
            data={
                'reference': unique_value('RESP-ROUTE').upper(),
                'name': 'Route Response Participant',
                'email': f"{unique_value('route-response')}@example.org",
                'phone': '',
                'status_value': 'prospective',
                'consent_status': 'pending',
                'communication_preference': 'email',
                'tags': '',
                'notes': '',
            },
            follow_redirects=False,
        )
        participant_id = int(participant_created.headers['location'].rsplit('/', 1)[-1])

        with SessionLocal() as db:
            first_activity = db.scalar(select(Activity).order_by(Activity.id.asc()))
            assert first_activity is not None
            study_id = first_activity.study_id
            activity_id = first_activity.id

        post_with_csrf(f'/studies/{study_id}/enrol', data={'participant_id': participant_id})
        post_with_csrf(f'/studies/{study_id}/invite/{participant_id}')

        with SessionLocal() as db:
            email = db.scalar(
                select(OutboxEmail)
                .where(OutboxEmail.recipient.like('%route-response%@example.org'))
                .order_by(OutboxEmail.id.desc())
            )
            assert email is not None
            token = email.body.split('token=')[1].strip()

        client.get(f'/join-study?token={token}')
        post_with_csrf('/join-study', data={'consent': 'true'})

        draft = post_with_csrf(
            f'/participant-portal/activity/{activity_id}',
            data={'action': 'draft', 'answer': 'draft only'},
            follow_redirects=False,
        )
        assert draft.status_code == 303

        with SessionLocal() as db:
            response = db.scalar(
                select(ActivityResponse).where(
                    ActivityResponse.activity_id == activity_id,
                    ActivityResponse.participant_id == participant_id,
                )
            )
            assert response is not None
            assert response.status == 'draft'
            assert response.submitted_at is None

        submit = post_with_csrf(
            f'/participant-portal/activity/{activity_id}',
            data={'action': 'submit', 'answer': 'final answer'},
            follow_redirects=False,
        )
        assert submit.status_code == 303

        with SessionLocal() as db:
            response = db.scalar(
                select(ActivityResponse).where(
                    ActivityResponse.activity_id == activity_id,
                    ActivityResponse.participant_id == participant_id,
                )
            )
            assert response is not None
            assert response.status == 'submitted'
            assert response.submitted_at is not None
            assert 'final answer' in response.value_json


def test_participant_portal_route_preserves_evidence_upload_response_association():
    import json
    from io import BytesIO
    from app.models import Activity, ActivityResponse, EvidenceFile, OutboxEmail

    with client:
        auth()
        participant_created = post_with_csrf(
            '/participants',
            data={
                'reference': unique_value('RESP-UPLOAD').upper(),
                'name': 'Upload Response Participant',
                'email': f"{unique_value('route-upload')}@example.org",
                'phone': '',
                'status_value': 'prospective',
                'consent_status': 'pending',
                'communication_preference': 'email',
                'tags': '',
                'notes': '',
            },
            follow_redirects=False,
        )
        participant_id = int(participant_created.headers['location'].rsplit('/', 1)[-1])

        with SessionLocal() as db:
            first_activity = db.scalar(select(Activity).order_by(Activity.id.asc()))
            assert first_activity is not None
            study_id = first_activity.study_id
            activity_id = first_activity.id

        post_with_csrf(f'/studies/{study_id}/enrol', data={'participant_id': participant_id})
        post_with_csrf(f'/studies/{study_id}/invite/{participant_id}')

        with SessionLocal() as db:
            email = db.scalar(
                select(OutboxEmail)
                .where(OutboxEmail.recipient.like('%route-upload%@example.org'))
                .order_by(OutboxEmail.id.desc())
            )
            assert email is not None
            token = email.body.split('token=')[1].strip()

        client.get(f'/join-study?token={token}')
        post_with_csrf('/join-study', data={'consent': 'true'})

        uploaded = post_with_csrf(
            f'/participant-portal/activity/{activity_id}',
            data={'action': 'submit', 'answer': ''},
            files={'upload': ('evidence.txt', BytesIO(b'ordinary evidence'), 'text/plain')},
            follow_redirects=False,
        )
        assert uploaded.status_code == 303

        with SessionLocal() as db:
            response = db.scalar(
                select(ActivityResponse).where(
                    ActivityResponse.activity_id == activity_id,
                    ActivityResponse.participant_id == participant_id,
                )
            )
            evidence = db.scalar(
                select(EvidenceFile).where(
                    EvidenceFile.activity_id == activity_id,
                    EvidenceFile.participant_id == participant_id,
                )
            )
            assert response is not None
            assert evidence is not None
            assert evidence.response_id == response.id
            payload = json.loads(response.value_json)
            assert payload.get('evidence_id') == evidence.id


def test_evidence_service_build_record_preserves_all_fields():
    from app.participant_services import build_evidence_file

    evidence = build_evidence_file(
        organisation_id=10,
        study_id=20,
        activity_id=30,
        participant_id=40,
        response_id=50,
        original_name='proof.txt',
        stored_name='abc123.txt',
        content_type='text/plain',
        size_bytes=123,
        sha256_hex='f' * 64,
        scan_status='pending',
        scan_detail='Awaiting Microsoft Defender for Storage on-upload scan.',
        storage_provider='local',
        blob_uri='https://example.invalid/blob',
    )

    assert evidence.organisation_id == 10
    assert evidence.study_id == 20
    assert evidence.activity_id == 30
    assert evidence.participant_id == 40
    assert evidence.response_id == 50
    assert evidence.original_name == 'proof.txt'
    assert evidence.stored_name == 'abc123.txt'
    assert evidence.content_type == 'text/plain'
    assert evidence.size_bytes == 123
    assert evidence.sha256_hex == 'f' * 64
    assert evidence.scan_status == 'pending'
    assert evidence.scan_detail == 'Awaiting Microsoft Defender for Storage on-upload scan.'
    assert evidence.storage_provider == 'local'
    assert evidence.blob_uri == 'https://example.invalid/blob'


def test_evidence_service_org_scoped_lookup_returns_none_for_other_org():
    from app.models import Activity, EvidenceFile, Organisation, Participant, Study
    from app.participant_services import resolve_org_scoped_evidence

    with SessionLocal() as db:
        owner = db.scalar(select(User).where(User.email == 'admin@politis.local'))
        assert owner is not None
        study_row = db.scalar(
            select(Study)
            .where(Study.organisation_id == owner.organisation_id)
            .order_by(Study.id.asc())
        )
        activity_row = db.scalar(
            select(Activity)
            .where(Activity.study_id == study_row.id)
            .order_by(Activity.id.asc())
        )
        participant_row = Participant(
            organisation_id=owner.organisation_id,
            reference=unique_value('EVID-SCOPE').upper(),
            name='Evidence Scope Participant',
            email=None,
            phone=None,
            status='prospective',
            consent_status='pending',
            communication_preference='email',
            tags='',
            demographics_json='{}',
            notes='',
            created_by_id=owner.id,
        )
        db.add(participant_row)
        db.flush()
        evidence = EvidenceFile(
            organisation_id=owner.organisation_id,
            study_id=study_row.id,
            activity_id=activity_row.id,
            participant_id=participant_row.id,
            response_id=None,
            original_name='scope.txt',
            stored_name=f"{unique_value('scope-file')}.txt",
            content_type='text/plain',
            size_bytes=1,
            sha256_hex='0' * 64,
            scan_status='pending',
            scan_detail='',
            storage_provider='local',
            blob_uri='',
        )
        db.add(evidence)
        db.flush()
        other_org = Organisation(
            name=unique_value('Evidence Org'),
            slug=unique_value('evidence-org').lower(),
        )
        db.add(other_org)
        db.flush()

        assert resolve_org_scoped_evidence(db, owner.organisation_id, evidence.id) is not None
        assert resolve_org_scoped_evidence(db, other_org.id, evidence.id) is None


@pytest.mark.parametrize('scan_status', ['pending', 'infected', 'failed', 'unknown', 'not_scanned', 'scan_failed'])
def test_evidence_service_downloadable_only_for_clean(scan_status):
    from app.participant_services import is_evidence_downloadable

    assert is_evidence_downloadable(scan_status) is False
    assert is_evidence_downloadable('clean') is True


def test_messaging_service_builders_preserve_sender_semantics():
    from app.models import Participant, ParticipantInvitation, Study
    from app.participant_services import create_participant_message, create_researcher_message

    with SessionLocal() as db:
        owner = db.scalar(select(User).where(User.email == 'admin@politis.local'))
        assert owner is not None
        study_row = db.scalar(
            select(Study)
            .where(Study.organisation_id == owner.organisation_id)
            .order_by(Study.id.asc())
        )
        assert study_row is not None
        participant_row = db.scalar(
            select(Participant)
            .where(Participant.organisation_id == owner.organisation_id)
            .order_by(Participant.id.asc())
        )
        assert participant_row is not None

        invitation = ParticipantInvitation(
            organisation_id=owner.organisation_id,
            participant_id=participant_row.id,
            study_id=study_row.id,
            token_hash=unique_value('MSG-TOKEN'),
            expires_at=now() + timedelta(days=1),
            invited_by_id=owner.id,
        )

        participant_message = create_participant_message(invitation, body='  participant hello  ')
        assert participant_message.organisation_id == owner.organisation_id
        assert participant_message.study_id == study_row.id
        assert participant_message.participant_id == participant_row.id
        assert participant_message.sender_type == 'participant'
        assert participant_message.sender_user_id is None
        assert participant_message.body == 'participant hello'

        researcher_message = create_researcher_message(
            organisation_id=owner.organisation_id,
            study_id=study_row.id,
            participant_id=participant_row.id,
            sender_user_id=owner.id,
            body='  researcher hello  ',
            internal_note=True,
        )
        assert researcher_message.organisation_id == owner.organisation_id
        assert researcher_message.study_id == study_row.id
        assert researcher_message.participant_id == participant_row.id
        assert researcher_message.sender_type == 'researcher'
        assert researcher_message.sender_user_id == owner.id
        assert researcher_message.body == 'researcher hello'
        assert researcher_message.internal_note is True


def test_messaging_service_visible_lookup_excludes_internal_notes_and_orders_created_at():
    from app.models import Participant, ParticipantMessage, Study
    from app.participant_services import list_participant_visible_messages

    with SessionLocal() as db:
        owner = db.scalar(select(User).where(User.email == 'admin@politis.local'))
        assert owner is not None
        study_row = db.scalar(
            select(Study)
            .where(Study.organisation_id == owner.organisation_id)
            .order_by(Study.id.asc())
        )
        assert study_row is not None
        participant_row = db.scalar(
            select(Participant)
            .where(Participant.organisation_id == owner.organisation_id)
            .order_by(Participant.id.asc())
        )
        assert participant_row is not None

        public_early = ParticipantMessage(
            organisation_id=owner.organisation_id,
            study_id=study_row.id,
            participant_id=participant_row.id,
            sender_type='participant',
            body=unique_value('PUBLIC-EARLY'),
            created_at=now() - timedelta(minutes=2),
        )
        internal = ParticipantMessage(
            organisation_id=owner.organisation_id,
            study_id=study_row.id,
            participant_id=participant_row.id,
            sender_type='researcher',
            sender_user_id=owner.id,
            body=unique_value('INTERNAL'),
            internal_note=True,
            created_at=now() - timedelta(minutes=1),
        )
        public_late = ParticipantMessage(
            organisation_id=owner.organisation_id,
            study_id=study_row.id,
            participant_id=participant_row.id,
            sender_type='researcher',
            sender_user_id=owner.id,
            body=unique_value('PUBLIC-LATE'),
            internal_note=False,
            created_at=now(),
        )

        db.add_all([public_late, internal, public_early])
        db.flush()

        visible = list_participant_visible_messages(
            db,
            study_id=study_row.id,
            participant_id=participant_row.id,
        )

        visible_ids = [row.id for row in visible]
        assert public_early.id in visible_ids
        assert public_late.id in visible_ids
        assert internal.id not in visible_ids

        public_rows = [row for row in visible if row.id in {public_early.id, public_late.id}]
        assert [row.id for row in public_rows] == [public_early.id, public_late.id]

        db.rollback()


def test_messaging_service_helpers_perform_no_commit_by_themselves():
    from app.models import Participant, ParticipantMessage, Study
    from app.participant_services import create_researcher_message

    marker = unique_value('MSG-NOCOMMIT')

    with SessionLocal() as db:
        owner = db.scalar(select(User).where(User.email == 'admin@politis.local'))
        assert owner is not None
        study_row = db.scalar(
            select(Study)
            .where(Study.organisation_id == owner.organisation_id)
            .order_by(Study.id.asc())
        )
        assert study_row is not None
        participant_row = db.scalar(
            select(Participant)
            .where(Participant.organisation_id == owner.organisation_id)
            .order_by(Participant.id.asc())
        )
        assert participant_row is not None

        message = create_researcher_message(
            organisation_id=owner.organisation_id,
            study_id=study_row.id,
            participant_id=participant_row.id,
            sender_user_id=owner.id,
            body=marker,
            internal_note=False,
        )
        db.add(message)
        db.rollback()

    with SessionLocal() as db:
        persisted = db.scalar(select(ParticipantMessage).where(ParticipantMessage.body == marker))
        assert persisted is None


def test_evidence_service_helpers_perform_no_commit_and_no_storage_access(monkeypatch):
    from app.models import Activity, EvidenceFile, Participant, Study
    from app.participant_services import build_evidence_file

    def fail_storage_access(*_args, **_kwargs):
        raise AssertionError('storage access should not occur')

    monkeypatch.setattr('app.storage.storage.path', fail_storage_access)
    monkeypatch.setattr('app.storage.storage.save_stream', fail_storage_access)

    with SessionLocal() as db:
        owner = db.scalar(select(User).where(User.email == 'admin@politis.local'))
        assert owner is not None
        study_row = db.scalar(
            select(Study)
            .where(Study.organisation_id == owner.organisation_id)
            .order_by(Study.id.asc())
        )
        activity_row = db.scalar(
            select(Activity)
            .where(Activity.study_id == study_row.id)
            .order_by(Activity.id.asc())
        )
        participant_row = Participant(
            organisation_id=owner.organisation_id,
            reference=unique_value('EVID-NOCOMMIT').upper(),
            name='Evidence No Commit',
            email=None,
            phone=None,
            status='prospective',
            consent_status='pending',
            communication_preference='email',
            tags='',
            demographics_json='{}',
            notes='',
            created_by_id=owner.id,
        )
        db.add(participant_row)
        db.commit()
        organisation_id = owner.organisation_id
        participant_id = participant_row.id
        activity_id = activity_row.id
        study_id = study_row.id

    with SessionLocal() as db:
        evidence = build_evidence_file(
            organisation_id=organisation_id,
            study_id=study_id,
            activity_id=activity_id,
            participant_id=participant_id,
            response_id=None,
            original_name='no-commit.txt',
            stored_name='no-commit-key.txt',
            content_type='text/plain',
            size_bytes=10,
            sha256_hex='1' * 64,
            scan_status='pending',
            scan_detail='',
            storage_provider='local',
            blob_uri='',
        )
        db.add(evidence)
        db.rollback()

    with SessionLocal() as db:
        row = db.scalar(
            select(EvidenceFile).where(EvidenceFile.stored_name == 'no-commit-key.txt')
        )
        assert row is None


def test_participant_upload_route_still_creates_identical_evidence_metadata():
    from io import BytesIO
    from app.models import Activity, ActivityResponse, EvidenceFile, OutboxEmail

    with client:
        auth()
        created = post_with_csrf(
            '/participants',
            data={
                'reference': unique_value('EVID-UPLOAD').upper(),
                'name': 'Evidence Upload Participant',
                'email': f"{unique_value('evidence-upload')}@example.org",
                'phone': '',
                'status_value': 'prospective',
                'consent_status': 'pending',
                'communication_preference': 'email',
                'tags': '',
                'notes': '',
            },
            follow_redirects=False,
        )
        participant_id = int(created.headers['location'].rsplit('/', 1)[-1])

        with SessionLocal() as db:
            first_activity = db.scalar(select(Activity).order_by(Activity.id.asc()))
            assert first_activity is not None
            study_id = first_activity.study_id
            activity_id = first_activity.id

        post_with_csrf(f'/studies/{study_id}/enrol', data={'participant_id': participant_id})
        post_with_csrf(f'/studies/{study_id}/invite/{participant_id}')

        with SessionLocal() as db:
            email = db.scalar(
                select(OutboxEmail)
                .where(OutboxEmail.recipient.like('%evidence-upload%@example.org'))
                .order_by(OutboxEmail.id.desc())
            )
            assert email is not None
            token = email.body.split('token=')[1].strip()

        client.get(f'/join-study?token={token}')
        post_with_csrf('/join-study', data={'consent': 'true'})

        uploaded = post_with_csrf(
            f'/participant-portal/activity/{activity_id}',
            data={'action': 'submit', 'answer': ''},
            files={'upload': ('metadata.txt', BytesIO(b'ordinary evidence'), 'text/plain')},
            follow_redirects=False,
        )
        assert uploaded.status_code == 303

        with SessionLocal() as db:
            response = db.scalar(
                select(ActivityResponse).where(
                    ActivityResponse.activity_id == activity_id,
                    ActivityResponse.participant_id == participant_id,
                )
            )
            evidence = db.scalar(
                select(EvidenceFile).where(
                    EvidenceFile.activity_id == activity_id,
                    EvidenceFile.participant_id == participant_id,
                )
            )
            assert response is not None
            assert evidence is not None
            assert evidence.organisation_id == response.organisation_id
            assert evidence.study_id == response.study_id
            assert evidence.activity_id == response.activity_id
            assert evidence.participant_id == response.participant_id
            assert evidence.response_id == response.id
            assert evidence.original_name == 'metadata.txt'
            assert evidence.content_type == 'text/plain'
            assert evidence.size_bytes == len(b'ordinary evidence')
            assert evidence.scan_status == 'not_configured'


def test_clean_evidence_download_remains_authorised_and_downloadable(tmp_path):
    import io
    from app.models import Activity, EvidenceFile, Participant, Study, User
    from app.storage import storage

    original_storage_path = settings.local_storage_path
    try:
        settings.local_storage_path = str(tmp_path)
        with client:
            client.cookies.clear()
            auth()
            with SessionLocal() as db:
                owner = db.scalar(select(User).where(User.email == 'admin@politis.local'))
                study = db.scalar(select(Study).where(Study.organisation_id == owner.organisation_id).order_by(Study.id.asc()))
                activity = db.scalar(select(Activity).where(Activity.study_id == study.id).order_by(Activity.id.asc()))
                participant = Participant(
                    organisation_id=owner.organisation_id,
                    reference=unique_value('EVID-CLEAN').upper(),
                    name='Evidence Clean Participant',
                    email=None,
                    phone=None,
                    status='prospective',
                    consent_status='pending',
                    communication_preference='email',
                    tags='',
                    demographics_json='{}',
                    notes='',
                    created_by_id=owner.id,
                )
                db.add(participant)
                db.flush()
                stored = storage.save_stream(io.BytesIO(b'clean evidence'), 'clean.txt', 1024)
                evidence = EvidenceFile(
                    organisation_id=owner.organisation_id,
                    study_id=study.id,
                    activity_id=activity.id,
                    participant_id=participant.id,
                    response_id=None,
                    original_name='clean.txt',
                    stored_name=stored.key,
                    content_type='text/plain',
                    size_bytes=stored.size,
                    sha256_hex=stored.sha256_hex,
                    scan_status='clean',
                    scan_detail='',
                    storage_provider=stored.provider,
                    blob_uri=stored.uri,
                )
                db.add(evidence)
                db.commit()
                evidence_id = evidence.id

            response = client.get(f'/evidence/{evidence_id}')
            assert response.status_code == 200
            assert response.content == b'clean evidence'
            assert response.headers['content-type'].startswith('text/plain')
    finally:
        settings.local_storage_path = original_storage_path


def _create_participant_invitation_for_api(email_suffix: str = 'api-auth', study_id: int | None = None) -> tuple[str, int, int]:
    from app.models import Activity, OutboxEmail

    with client:
        client.cookies.clear()
        auth()
        recipient = f"{unique_value(email_suffix)}@example.org"
        created = post_with_csrf(
            '/participants',
            data={
                'reference': unique_value('APIAUTH').upper(),
                'name': 'Participant API Auth',
            'email': recipient,
                'phone': '',
                'status_value': 'prospective',
                'consent_status': 'pending',
                'communication_preference': 'email',
                'tags': '',
                'notes': '',
            },
            follow_redirects=False,
        )
        participant_id = int(created.headers['location'].rsplit('/', 1)[-1])

        with SessionLocal() as db:
            first_activity = db.scalar(select(Activity).order_by(Activity.id.asc()))
            assert first_activity is not None
            study_id = study_id or first_activity.study_id

        post_with_csrf(f'/studies/{study_id}/enrol', data={'participant_id': participant_id})
        post_with_csrf(f'/studies/{study_id}/invite/{participant_id}')

        with SessionLocal() as db:
            email = db.scalar(
                select(OutboxEmail)
                .where(OutboxEmail.recipient == recipient)
                .order_by(OutboxEmail.id.desc())
            )
            assert email is not None
            token = email.body.split('token=')[1].strip()
        return token, participant_id, study_id


def _exchange_participant_api_session(invitation_token: str):
    return client.post(
        '/api/v1/participant/session/exchange',
        json={'invitation_token': invitation_token},
        follow_redirects=False,
    )


def _exchange_participant_api_session_with_payload(payload: dict):
    return client.post(
        '/api/v1/participant/session/exchange',
        json=payload,
        follow_redirects=False,
    )


def _password_credential_for_api(email_suffix: str = 'password-login'):
    """Create a fictional, accepted participant with an explicit credential."""
    from app.models import Participant, ParticipantInvitation, ParticipantPasswordCredential
    from app.security import hash_password, token_hash

    token, participant_id, study_id = _create_participant_invitation_for_api(email_suffix)
    identifier = f"{unique_value('reviewer').lower()}@example.org"
    password = 'A-long-test-password-123!'
    with SessionLocal() as db:
        invitation = db.scalar(select(ParticipantInvitation).where(ParticipantInvitation.token_hash == token_hash(token)))
        participant_row = db.get(Participant, participant_id)
        assert invitation is not None and participant_row is not None
        invitation.accepted_at = now()
        participant_row.consent_status = 'granted'
        participant_row.status = 'active'
        credential = ParticipantPasswordCredential(
            organisation_id=participant_row.organisation_id,
            participant_id=participant_row.id,
            participant_invitation_id=invitation.id,
            login_identifier_normalised=identifier,
            password_hash=hash_password(password),
            enabled=True,
        )
        db.add(credential)
        db.commit()
        return identifier, password, participant_id, study_id, invitation.id, credential.id


def _password_login(username: str, password: str):
    return client.post(
        '/api/v1/participant/session/password',
        json={'username': username, 'password': password},
        follow_redirects=False,
    )


def _pending_store_reviewer_credential(email_suffix: str = 'preconsent-reviewer'):
    """Provision a pending-consent credential through the owner/admin UI."""
    from app.models import Activity, AuditEvent, Participant, ParticipantInvitation
    from app.security import token_hash

    token, participant_id, study_id = _create_participant_invitation_for_api(email_suffix)
    identifier = f"{unique_value('store-reviewer').lower()}"
    password = 'A-long-reviewer-test-password-123!'
    with SessionLocal() as db:
        invitation = db.scalar(
            select(ParticipantInvitation).where(
                ParticipantInvitation.token_hash == token_hash(token)
            )
        )
        participant_row = db.get(Participant, participant_id)
        activity_id = db.scalar(
            select(Activity.id).where(Activity.study_id == study_id).order_by(Activity.id)
        )
        assert invitation is not None and participant_row is not None and activity_id is not None
        invitation_id = invitation.id

    designated = post_with_csrf(
        f'/participants/{participant_id}/update',
        data={
            'name': 'Participant API Auth',
            'email': f'{email_suffix}@example.org',
            'phone': '',
            'status_value': 'invited',
            'consent_status': 'pending',
            'communication_preference': 'email',
            'tags': 'fictional,store-review',
            'notes': '',
            'demographics_json': '{}',
            'is_store_reviewer': 'true',
        },
        follow_redirects=False,
    )
    assert designated.status_code == 303
    provisioned = post_with_csrf(
        f'/participants/{participant_id}/password-credential',
        data={
            'invitation_id': invitation_id,
            'login_identifier': identifier,
            'password': password,
            'enabled': 'true',
        },
        follow_redirects=False,
    )
    assert provisioned.status_code == 303
    with SessionLocal() as db:
        designation_audit = db.scalar(
            select(AuditEvent).where(
                AuditEvent.action == 'participant.store_reviewer_designation_changed',
                AuditEvent.entity_id == str(participant_id),
            )
        )
        assert designation_audit is not None
    return identifier, password, participant_id, study_id, invitation_id, activity_id


def test_preconsent_credential_requires_explicit_owner_controlled_store_reviewer_designation():
    from app.models import AuditEvent, Participant, ParticipantInvitation, ParticipantPasswordCredential
    from app.security import token_hash

    with client:
        client.cookies.clear()
        auth()
        token, participant_id, _study_id = _create_participant_invitation_for_api('ordinary-preconsent')
        with SessionLocal() as db:
            invitation = db.scalar(
                select(ParticipantInvitation).where(
                    ParticipantInvitation.token_hash == token_hash(token)
                )
            )
            assert invitation is not None
            invitation_id = invitation.id
        rejected = post_with_csrf(
            f'/participants/{participant_id}/password-credential',
            data={
                'invitation_id': invitation_id,
                'login_identifier': unique_value('ordinary-reviewer').lower(),
                'password': 'A-long-test-password-123!',
                'enabled': 'true',
            },
        )
        assert rejected.status_code == 400
        assert 'eligible participant invitation' in rejected.text
        with SessionLocal() as db:
            participant_row = db.get(Participant, participant_id)
            invitation = db.get(ParticipantInvitation, invitation_id)
            credential = db.scalar(
                select(ParticipantPasswordCredential).where(
                    ParticipantPasswordCredential.participant_id == participant_id
                )
            )
            assert participant_row is not None and participant_row.is_store_reviewer is False
            assert participant_row.consent_status == 'pending'
            assert invitation is not None and invitation.accepted_at is None
            assert credential is None

        identifier, _password, reviewer_id, _study_id, reviewer_invitation_id, _activity_id = (
            _pending_store_reviewer_credential('designated-preconsent')
        )
        page = client.get(f'/participants/{reviewer_id}')
        assert page.status_code == 200
        assert 'Designated fictional store-review participant' in page.text
        assert 'Consent still required.' in page.text
        assert 'consent pending' in page.text
        with SessionLocal() as db:
            participant_row = db.get(Participant, reviewer_id)
            invitation = db.get(ParticipantInvitation, reviewer_invitation_id)
            credential = db.scalar(
                select(ParticipantPasswordCredential).where(
                    ParticipantPasswordCredential.participant_id == reviewer_id
                )
            )
            assert participant_row is not None and participant_row.is_store_reviewer is True
            assert participant_row.consent_status == 'pending'
            assert participant_row.status == 'invited'
            assert invitation is not None and invitation.accepted_at is None
            assert credential is not None and credential.login_identifier_normalised == identifier
            assert db.scalar(
                select(AuditEvent).where(
                    AuditEvent.action.in_([
                        'participant.api_consent_accepted',
                        'participant.invitation_accepted',
                    ]),
                    AuditEvent.entity_id == str(reviewer_id),
                )
            ) is None


def test_preconsent_reviewer_password_session_is_consent_only_until_normal_acceptance():
    from app.models import Participant, ParticipantAppAccessCode, ParticipantInvitation

    with client:
        client.cookies.clear()
        auth()
        identifier, password, participant_id, study_id, invitation_id, activity_id = (
            _pending_store_reviewer_credential('reviewer-consent-gate')
        )
        login_response = _password_login(identifier, password)
        assert login_response.status_code == 200
        payload = login_response.json()
        assert payload['next_action'] == 'consent_required'
        assert payload['participant']['consent_status'] == 'pending'
        assert payload['invitation']['study_id'] == study_id
        token = payload['session']['access_token']
        headers = {'Authorization': f'Bearer {token}'}

        session = client.get('/api/v1/participant/session', headers=headers)
        assert session.status_code == 200
        assert session.json()['next_action'] == 'consent_required'
        documents = client.get('/api/v1/participant/legal-documents', headers=headers)
        assert documents.status_code == 200
        document_hashes = {
            item['document_type']: item['content_sha256']
            for item in documents.json()['documents']
        }
        for method, path, kwargs in (
            ('get', '/api/v1/participant/portal', {}),
            ('get', '/api/v1/participant/activities', {}),
            ('get', '/api/v1/participant/submissions', {}),
            ('get', '/api/v1/participant/messages', {}),
            ('get', '/api/v1/participant/session/available-studies', {}),
            ('put', f'/api/v1/participant/activities/{activity_id}/draft', {
                'json': {'answer': 'must not persist'},
                'headers': {**headers, 'Idempotency-Key': 'preconsent-draft'},
            }),
            ('post', f'/api/v1/participant/activities/{activity_id}/submit', {
                'json': {'answer': 'must not persist'},
                'headers': {**headers, 'Idempotency-Key': 'preconsent-submit'},
            }),
            ('get', '/api/v1/participant/evidence/999999/status', {}),
        ):
            call_headers = kwargs.pop('headers', headers)
            response = getattr(client, method)(path, headers=call_headers, **kwargs)
            assert response.status_code == 403, (method, path, response.text)

        with SessionLocal() as db:
            participant_row = db.get(Participant, participant_id)
            invitation = db.get(ParticipantInvitation, invitation_id)
            assert participant_row is not None and participant_row.consent_status == 'pending'
            assert invitation is not None and invitation.accepted_at is None
            assert db.scalar(
                select(ParticipantAppAccessCode).where(
                    ParticipantAppAccessCode.participant_invitation_id == invitation_id
                )
            ) is None

        accepted = client.post(
            '/api/v1/participant/consent',
            json={'consent': True, 'document_hashes': document_hashes},
            headers=headers,
        )
        assert accepted.status_code == 200
        assert client.get('/api/v1/participant/session', headers=headers).json()['next_action'] == 'portal'
        assert client.get('/api/v1/participant/activities', headers=headers).status_code == 200

        second_login = _password_login(identifier, password)
        assert second_login.status_code == 200
        assert second_login.json()['next_action'] == 'portal'
        assert second_login.json()['session']['access_token'] != token
        assert client.get('/api/v1/participant/session', headers=headers).status_code == 401


def test_preconsent_reviewer_password_rotation_revokes_old_secret_and_session():
    from app.models import ParticipantPasswordCredential

    with client:
        client.cookies.clear()
        auth()
        identifier, password, participant_id, _study_id, invitation_id, _activity_id = (
            _pending_store_reviewer_credential('reviewer-rotation')
        )
        first = _password_login(identifier, password)
        assert first.status_code == 200
        old_token = first.json()['session']['access_token']
        new_password = 'A-different-long-reviewer-password-456!'
        rotated = post_with_csrf(
            f'/participants/{participant_id}/password-credential',
            data={
                'invitation_id': invitation_id,
                'login_identifier': identifier,
                'password': new_password,
                'enabled': 'true',
            },
            follow_redirects=False,
        )
        assert rotated.status_code == 303
        assert _password_login(identifier, password).status_code == 401
        assert _password_login(identifier, new_password).status_code == 200
        assert client.get(
            '/api/v1/participant/session',
            headers={'Authorization': f'Bearer {old_token}'},
        ).status_code == 401
        with SessionLocal() as db:
            credential = db.scalar(
                select(ParticipantPasswordCredential).where(
                    ParticipantPasswordCredential.participant_id == participant_id
                )
            )
            assert credential is not None and credential.rotated_at is not None


def test_removing_store_reviewer_designation_revokes_pending_password_session():
    from app.models import PublicAuthSession
    from app.security import token_hash

    with client:
        client.cookies.clear()
        auth()
        identifier, password, participant_id, _study_id, _invitation_id, _activity_id = (
            _pending_store_reviewer_credential('reviewer-designation-revoked')
        )
        login_response = _password_login(identifier, password)
        assert login_response.status_code == 200
        api_token = login_response.json()['session']['access_token']
        removed = post_with_csrf(
            f'/participants/{participant_id}/update',
            data={
                'name': 'Participant API Auth',
                'email': 'reviewer-designation-revoked@example.org',
                'phone': '',
                'status_value': 'invited',
                'consent_status': 'pending',
                'communication_preference': 'email',
                'tags': 'fictional,store-review',
                'notes': '',
                'demographics_json': '{}',
            },
            follow_redirects=False,
        )
        assert removed.status_code == 303
        assert client.get(
            '/api/v1/participant/session',
            headers={'Authorization': f'Bearer {api_token}'},
        ).status_code == 401
        with SessionLocal() as db:
            session_row = db.scalar(
                select(PublicAuthSession).where(
                    PublicAuthSession.session_hash == token_hash(api_token)
                )
            )
            assert session_row is not None and session_row.revoked_at is not None


def test_store_reviewer_pending_second_study_is_not_switchable_before_its_consent():
    from app.models import ParticipantInvitation, Project, Study, StudyEnrolment, User
    from app.security import token_hash

    with client:
        client.cookies.clear()
        auth()
        identifier, password, participant_id, study_id, _invitation_id, _activity_id = (
            _pending_store_reviewer_credential('reviewer-second-study')
        )
        login_response = _password_login(identifier, password)
        token = login_response.json()['session']['access_token']
        headers = {'Authorization': f'Bearer {token}'}
        documents = client.get('/api/v1/participant/legal-documents', headers=headers).json()[
            'documents'
        ]
        accepted = client.post(
            '/api/v1/participant/consent',
            json={
                'consent': True,
                'document_hashes': {
                    item['document_type']: item['content_sha256'] for item in documents
                },
            },
            headers=headers,
        )
        assert accepted.status_code == 200

        with SessionLocal() as db:
            first_study = db.get(Study, study_id)
            owner = db.scalar(select(User).where(User.email == 'admin@politis.local'))
            assert first_study is not None and owner is not None
            project = db.get(Project, first_study.project_id)
            assert project is not None
            second_study = Study(
                organisation_id=first_study.organisation_id,
                project_id=project.id,
                title='Pending reviewer consent study',
                code=unique_value('REVIEW-PENDING').upper(),
                created_by_id=owner.id,
            )
            db.add(second_study)
            db.flush()
            db.add(
                StudyEnrolment(
                    organisation_id=first_study.organisation_id,
                    study_id=second_study.id,
                    participant_id=participant_id,
                )
            )
            second_invitation = ParticipantInvitation(
                organisation_id=first_study.organisation_id,
                participant_id=participant_id,
                study_id=second_study.id,
                token_hash=token_hash(unique_value('reviewer-second-invitation')),
                expires_at=now() + timedelta(days=1),
                invited_by_id=owner.id,
            )
            db.add(second_invitation)
            db.commit()
            second_study_id = second_study.id

        available = client.get(
            '/api/v1/participant/session/available-studies', headers=headers
        )
        assert available.status_code == 200
        assert {item['study_id'] for item in available.json()['data']} == {study_id}
        switched = client.post(
            '/api/v1/participant/session/switch',
            json={'study_id': second_study_id},
            headers=headers,
        )
        assert switched.status_code == 403


def test_apple_and_google_store_reviewer_credentials_remain_separate():
    from app.models import ParticipantPasswordCredential, PublicAuthSession
    from app.security import token_hash

    with client:
        client.cookies.clear()
        auth()
        google = _pending_store_reviewer_credential('google-review-account')
        apple = _pending_store_reviewer_credential('apple-review-account')
        google_login = _password_login(google[0], google[1])
        apple_login = _password_login(apple[0], apple[1])
        assert google_login.status_code == 200
        assert apple_login.status_code == 200
        assert google_login.json()['session']['access_token'] != apple_login.json()['session'][
            'access_token'
        ]
        with SessionLocal() as db:
            google_session = db.scalar(
                select(PublicAuthSession).where(
                    PublicAuthSession.session_hash
                    == token_hash(google_login.json()['session']['access_token'])
                )
            )
            apple_session = db.scalar(
                select(PublicAuthSession).where(
                    PublicAuthSession.session_hash
                    == token_hash(apple_login.json()['session']['access_token'])
                )
            )
            assert google_session is not None
            assert apple_session is not None
            assert google_session.participant_invitation_id == google[4]
            assert apple_session.participant_invitation_id == apple[4]
            credentials = db.scalars(
                select(ParticipantPasswordCredential).where(
                    ParticipantPasswordCredential.participant_id.in_([google[2], apple[2]])
                )
            ).all()
            assert len(credentials) == 2
            assert {item.participant_id for item in credentials} == {google[2], apple[2]}
            assert len({item.login_identifier_normalised for item in credentials}) == 2


def test_store_reviewer_designation_and_pending_invitation_cannot_be_forged_across_roles_or_tenants():
    from app.models import Organisation, Participant, ParticipantInvitation, Project, Study, StudyEnrolment, User
    from app.security import hash_password, token_hash

    with client:
        client.cookies.clear()
        auth()
        _token, participant_id, _study_id = _create_participant_invitation_for_api('reviewer-forgery')
        researcher_email = f"{unique_value('reviewer-researcher')}@example.org"
        researcher_password = 'SecurePass123!'
        with SessionLocal() as db:
            participant_row = db.get(Participant, participant_id)
            owner = db.scalar(select(User).where(User.email == 'admin@politis.local'))
            assert participant_row is not None and owner is not None
            researcher = User(
                organisation_id=owner.organisation_id,
                name='Reviewer designation researcher',
                email=researcher_email,
                password_hash=hash_password(researcher_password),
                role='researcher',
            )
            db.add(researcher)
            db.flush()
            participant_row.created_by_id = researcher.id

            other_org = Organisation(
                name=unique_value('Other reviewer org'),
                slug=unique_value('other-reviewer-org').lower(),
            )
            db.add(other_org)
            db.flush()
            other_owner = User(
                organisation_id=other_org.id,
                name='Other owner',
                email=f"{unique_value('other-owner')}@example.org",
                password_hash=hash_password('OtherSecurePass123!'),
                role='owner',
            )
            db.add(other_owner)
            db.flush()
            other_project = Project(
                organisation_id=other_org.id,
                title='Other project',
                code=unique_value('OTHER-PROJECT').upper(),
                created_by_id=other_owner.id,
            )
            db.add(other_project)
            db.flush()
            other_study = Study(
                organisation_id=other_org.id,
                project_id=other_project.id,
                title='Other study',
                code=unique_value('OTHER-STUDY').upper(),
                created_by_id=other_owner.id,
            )
            other_participant = Participant(
                organisation_id=other_org.id,
                reference=unique_value('OTHER-P').upper(),
                name='Other participant',
                created_by_id=other_owner.id,
                is_store_reviewer=True,
            )
            db.add_all([other_study, other_participant])
            db.flush()
            db.add(
                StudyEnrolment(
                    organisation_id=other_org.id,
                    study_id=other_study.id,
                    participant_id=other_participant.id,
                )
            )
            other_invitation = ParticipantInvitation(
                organisation_id=other_org.id,
                participant_id=other_participant.id,
                study_id=other_study.id,
                token_hash=token_hash(unique_value('other-invitation')),
                expires_at=now() + timedelta(days=1),
                invited_by_id=other_owner.id,
            )
            db.add(other_invitation)
            db.commit()
            other_invitation_id = other_invitation.id

        client.cookies.clear()
        assert login_as(researcher_email, researcher_password).status_code == 303
        forged_designation = post_with_csrf(
            f'/participants/{participant_id}/update',
            data={
                'name': 'Participant API Auth',
                'email': 'reviewer-forgery@example.org',
                'phone': '',
                'status_value': 'invited',
                'consent_status': 'pending',
                'communication_preference': 'email',
                'tags': '',
                'notes': '',
                'demographics_json': '{}',
                'is_store_reviewer': 'true',
            },
            follow_redirects=False,
        )
        assert forged_designation.status_code == 303
        with SessionLocal() as db:
            participant_row = db.get(Participant, participant_id)
            assert participant_row is not None and participant_row.is_store_reviewer is False

        client.cookies.clear()
        auth()
        forged_invitation = post_with_csrf(
            f'/participants/{participant_id}/password-credential',
            data={
                'invitation_id': other_invitation_id,
                'login_identifier': unique_value('cross-tenant-reviewer').lower(),
                'password': 'A-long-test-password-123!',
                'enabled': 'true',
            },
        )
        assert forged_invitation.status_code == 400


@pytest.mark.parametrize('invalid_state', ['designation_removed', 'invitation_expired', 'enrolment_withdrawn', 'consent_withdrawn'])
def test_preconsent_reviewer_login_fails_closed_for_invalid_state(invalid_state):
    from app.models import Participant, ParticipantInvitation, StudyEnrolment

    with client:
        client.cookies.clear()
        auth()
        identifier, password, participant_id, study_id, invitation_id, _activity_id = (
            _pending_store_reviewer_credential(f'reviewer-invalid-{invalid_state}')
        )
        with SessionLocal() as db:
            participant_row = db.get(Participant, participant_id)
            invitation = db.get(ParticipantInvitation, invitation_id)
            enrolment = db.scalar(
                select(StudyEnrolment).where(
                    StudyEnrolment.participant_id == participant_id,
                    StudyEnrolment.study_id == study_id,
                )
            )
            assert participant_row is not None and invitation is not None and enrolment is not None
            if invalid_state == 'designation_removed':
                participant_row.is_store_reviewer = False
            elif invalid_state == 'invitation_expired':
                invitation.expires_at = now() - timedelta(seconds=1)
            elif invalid_state == 'enrolment_withdrawn':
                enrolment.status = 'withdrawn'
            else:
                participant_row.consent_status = 'withdrawn'
            db.commit()
        rejected = _password_login(identifier, password)
        assert rejected.status_code == 401
        assert rejected.json()['detail'] == 'Incorrect username or password.'


def test_participant_password_login_issues_the_normal_scoped_session_and_preserves_code_flow():
    from app.models import PublicAuthSession
    from app.security import token_hash

    identifier, password, participant_id, study_id, invitation_id, credential_id = _password_credential_for_api('password-success')
    with client:
        response = _password_login(identifier.upper(), password)
    assert response.status_code == 200
    assert response.headers.get('cache-control') == 'no-store'
    body = response.json()
    assert body['participant']['display_name'] == 'Participant API Auth'
    assert body['invitation']['study_id'] == study_id
    assert body['next_action'] == 'portal'
    api_token = body['session']['access_token']
    with SessionLocal() as db:
        session_row = db.scalar(select(PublicAuthSession).where(PublicAuthSession.session_hash == token_hash(api_token)))
        assert session_row is not None
        assert session_row.participant_invitation_id == invitation_id
        assert session_row.participant_password_credential_id == credential_id
    # Password login must not disturb a normal one-time-code/invitation exchange.
    token, _other_participant, _other_study = _create_participant_invitation_for_api('password-normal-flow')
    with client:
        assert _exchange_participant_api_session(token).status_code == 200


def test_participant_password_login_rejects_unknown_wrong_disabled_and_revoked_credentials_without_secrets():
    from app.models import ParticipantInvitation, ParticipantPasswordCredential

    identifier, password, _participant_id, _study_id, invitation_id, credential_id = _password_credential_for_api('password-reject')
    with client:
        wrong = _password_login(identifier, 'not-the-password')
        unknown = _password_login('unknown-reviewer@example.org', password)
    for response in (wrong, unknown):
        assert response.status_code == 401
        assert response.json()['detail'] == 'Incorrect username or password.'
        assert password not in response.text
        assert identifier not in response.text
    with SessionLocal() as db:
        credential = db.get(ParticipantPasswordCredential, credential_id)
        assert credential is not None
        credential.enabled = False
        db.commit()
    with client:
        assert _password_login(identifier, password).status_code == 401
    with SessionLocal() as db:
        credential = db.get(ParticipantPasswordCredential, credential_id)
        invitation = db.get(ParticipantInvitation, invitation_id)
        assert credential is not None and invitation is not None
        credential.enabled = True
        invitation.revoked_at = now()
        db.commit()
    with client:
        assert _password_login(identifier, password).status_code == 401


def test_password_authenticated_session_is_revoked_when_credential_is_disabled_or_invitation_is_revoked():
    from app.models import ParticipantInvitation, ParticipantPasswordCredential

    identifier, password, _participant_id, _study_id, invitation_id, credential_id = _password_credential_for_api('password-session-revocation')
    with client:
        response = _password_login(identifier, password)
        assert response.status_code == 200
        api_token = response.json()['session']['access_token']
    with SessionLocal() as db:
        credential = db.get(ParticipantPasswordCredential, credential_id)
        assert credential is not None
        credential.enabled = False
        db.commit()
    with client:
        assert client.get('/api/v1/participant/session', headers={'Authorization': f'Bearer {api_token}'}).status_code == 401
    with SessionLocal() as db:
        credential = db.get(ParticipantPasswordCredential, credential_id)
        invitation = db.get(ParticipantInvitation, invitation_id)
        assert credential is not None and invitation is not None
        credential.enabled = True
        invitation.revoked_at = now()
        db.commit()
    with client:
        assert _password_login(identifier, password).status_code == 401


def test_participant_api_exchange_creates_hashed_bearer_session_without_cookie_and_no_store():
    from app.models import AuditEvent, PublicAuthSession
    from app.participant_api.auth import PARTICIPANT_API_SCOPE
    from app.security import token_hash

    token, _participant_id, _study_id = _create_participant_invitation_for_api('api-auth-hash')

    with client:
        response = _exchange_participant_api_session(token)
        assert response.status_code == 200
        assert response.headers.get('cache-control') == 'no-store'
        assert 'public_auth_session=' not in (response.headers.get('set-cookie') or '')

        payload = response.json()
        raw_api_token = payload['session']['access_token']
        assert payload['session']['token_type'] == 'Bearer'
        assert payload['next_action'] == 'consent_required'

    with SessionLocal() as db:
        row = db.scalar(
            select(PublicAuthSession)
            .where(PublicAuthSession.scope == PARTICIPANT_API_SCOPE)
            .order_by(PublicAuthSession.id.desc())
        )
        assert row is not None
        assert row.session_hash == token_hash(raw_api_token)
        assert row.session_hash != raw_api_token
        event = db.scalar(
            select(AuditEvent)
            .where(AuditEvent.action == 'participant.api_session_exchanged')
            .order_by(AuditEvent.id.desc())
        )
        assert event is not None
        assert raw_api_token not in (event.detail or '')


def test_participant_api_exchange_rejects_unknown_expired_and_revoked_invitation_tokens():
    from app.models import ParticipantInvitation
    from app.security import token_hash

    token, _participant_id, _study_id = _create_participant_invitation_for_api('api-auth-invalid')

    with client:
        unknown = _exchange_participant_api_session('unknown-token-value')
        assert unknown.status_code == 400

    with SessionLocal() as db:
        invitation = db.scalar(
            select(ParticipantInvitation)
            .where(ParticipantInvitation.token_hash == token_hash(token))
        )
        assert invitation is not None
        invitation.expires_at = now() - timedelta(minutes=1)
        db.commit()

    with client:
        expired = _exchange_participant_api_session(token)
        assert expired.status_code == 400

    token_2, _participant_id, _study_id = _create_participant_invitation_for_api('api-auth-revoked')
    with SessionLocal() as db:
        invitation_2 = db.scalar(
            select(ParticipantInvitation)
            .where(ParticipantInvitation.token_hash == token_hash(token_2))
        )
        assert invitation_2 is not None
        invitation_2.revoked_at = now()
        db.commit()

    with client:
        revoked = _exchange_participant_api_session(token_2)
        assert revoked.status_code == 400


def test_participant_api_exchange_replay_returns_conflict_and_does_not_mint_second_token():
    from app.models import ParticipantInvitation, PublicAuthSession
    from app.participant_api.auth import PARTICIPANT_API_SCOPE
    from app.security import token_hash

    token, _participant_id, _study_id = _create_participant_invitation_for_api('api-auth-reuse')
    with client:
        first = _exchange_participant_api_session(token)
        second = _exchange_participant_api_session(token)
        assert first.status_code == 200
        assert second.status_code == 409
        assert second.json() == {'detail': 'A participant API session is already active for this invitation.'}

    with SessionLocal() as db:
        invitation = db.scalar(
            select(ParticipantInvitation)
            .where(ParticipantInvitation.token_hash == token_hash(token))
        )
        assert invitation is not None
        active_count = db.scalar(
            select(func.count(PublicAuthSession.id)).where(
                PublicAuthSession.scope == PARTICIPANT_API_SCOPE,
                PublicAuthSession.participant_invitation_id == invitation.id,
                PublicAuthSession.revoked_at.is_(None),
                PublicAuthSession.expires_at > now(),
            )
        )
        assert int(active_count or 0) == 1


def test_participant_api_exchange_replay_response_exposes_no_participant_or_token_data():
    token, _participant_id, _study_id = _create_participant_invitation_for_api('api-auth-replay-safe')
    with client:
        first = _exchange_participant_api_session(token)
        assert first.status_code == 200
        replay = _exchange_participant_api_session(token)
        assert replay.status_code == 409
        body = replay.json()
        assert 'participant' not in body
        assert 'session' not in body
        assert 'access_token' not in json.dumps(body)


def test_participant_api_exchange_rate_limit_is_enforced():
    with with_rate_limit_settings(
        rate_limit_enabled=True,
        rate_limit_window_seconds=60,
        rate_limit_invitation_accept_ip=1,
        rate_limit_invitation_accept_token=1,
    ):
        with client:
            first = _exchange_participant_api_session('invalid-token')
            assert first.status_code == 400
            blocked = _exchange_participant_api_session('invalid-token')
            assert blocked.status_code == 429


def test_participant_api_session_requires_valid_bearer_and_excludes_internal_fields():
    token, _participant_id, study_id = _create_participant_invitation_for_api('api-auth-session')

    with client:
        exchange = _exchange_participant_api_session(token)
        assert exchange.status_code == 200
        api_token = exchange.json()['session']['access_token']

        missing = client.get('/api/v1/participant/session', follow_redirects=False)
        assert missing.status_code == 401
        assert missing.headers.get('www-authenticate') == 'Bearer'

        malformed = client.get(
            '/api/v1/participant/session',
            headers={'Authorization': 'Bearer'},
            follow_redirects=False,
        )
        assert malformed.status_code == 401
        assert malformed.headers.get('www-authenticate') == 'Bearer'

        invalid = client.get(
            '/api/v1/participant/session',
            headers={'Authorization': 'Bearer invalid-value'},
            follow_redirects=False,
        )
        assert invalid.status_code == 401
        assert invalid.headers.get('www-authenticate') == 'Bearer'

        valid = client.get(
            '/api/v1/participant/session?participant_id=9999',
            headers={'Authorization': f'Bearer {api_token}'},
            follow_redirects=False,
        )
        assert valid.status_code == 200
        assert valid.headers.get('cache-control') == 'no-store'
        body = valid.json()
        assert 'participant_id' not in body['participant']
        assert body['study_scope'] == [study_id]
        assert 'session_hash' not in body
        assert 'token_hash' not in body


def test_participant_api_session_missing_bearer_with_html_accept_preserves_bearer_challenge_and_no_csrf_cookie():
    with client:
        response = client.get(
            '/api/v1/participant/session',
            headers={'Accept': 'text/html'},
            follow_redirects=False,
        )
        assert response.status_code == 401
        assert response.headers.get('www-authenticate') == 'Bearer'
        assert response.headers.get('content-type', '').startswith('application/json')
        assert response.json() == {'detail': 'Invalid or expired participant API credentials.'}
        assert 'csrf_session=' not in (response.headers.get('set-cookie') or '')


def test_participant_api_session_invalid_bearer_with_html_accept_preserves_bearer_challenge():
    with client:
        response = client.get(
            '/api/v1/participant/session',
            headers={
                'Accept': 'text/html',
                'Authorization': 'Bearer invalid-token',
            },
            follow_redirects=False,
        )
        assert response.status_code == 401
        assert response.headers.get('www-authenticate') == 'Bearer'
        assert response.headers.get('content-type', '').startswith('application/json')


def test_non_api_html_error_handling_remains_html_when_accept_requests_html():
    with client:
        response = client.get('/this-page-does-not-exist', headers={'Accept': 'text/html'}, follow_redirects=False)
        assert response.status_code == 404
        assert response.headers.get('content-type', '').startswith('text/html')


def test_participant_api_session_rejects_expired_or_revoked_session_rows():
    from app.models import ParticipantInvitation, PublicAuthSession
    from app.participant_api.auth import PARTICIPANT_API_SCOPE
    from app.security import new_token, token_hash

    invitation_token, _participant_id, _study_id = _create_participant_invitation_for_api('api-auth-expired')
    with client:
        exchange = _exchange_participant_api_session(invitation_token)
        assert exchange.status_code == 200

    with SessionLocal() as db:
        invitation = db.scalar(
            select(ParticipantInvitation).where(ParticipantInvitation.token_hash == token_hash(invitation_token))
        )
        assert invitation is not None
        active_session = db.scalar(
            select(PublicAuthSession).where(
                PublicAuthSession.scope == PARTICIPANT_API_SCOPE,
                PublicAuthSession.participant_invitation_id == invitation.id,
                PublicAuthSession.revoked_at.is_(None),
            )
        )
        assert active_session is not None
        active_session.revoked_at = now()
        expired_raw = new_token()
        db.add(
            PublicAuthSession(
                scope=PARTICIPANT_API_SCOPE,
                session_hash=token_hash(expired_raw),
                participant_invitation_id=invitation.id,
                expires_at=now() - timedelta(minutes=1),
            )
        )
        revoked_raw = new_token()
        db.add(
            PublicAuthSession(
                scope=PARTICIPANT_API_SCOPE,
                session_hash=token_hash(revoked_raw),
                participant_invitation_id=invitation.id,
                expires_at=now() + timedelta(hours=1),
                revoked_at=now(),
            )
        )
        db.commit()

    with client:
        expired = client.get(
            '/api/v1/participant/session',
            headers={'Authorization': f'Bearer {expired_raw}'},
            follow_redirects=False,
        )
        assert expired.status_code == 401
        assert expired.headers.get('www-authenticate') == 'Bearer'
        revoked = client.get(
            '/api/v1/participant/session',
            headers={'Authorization': f'Bearer {revoked_raw}'},
            follow_redirects=False,
        )
        assert revoked.status_code == 401
        assert revoked.headers.get('www-authenticate') == 'Bearer'


def test_participant_api_logout_requires_valid_bearer_and_sets_www_authenticate_header():
    with client:
        missing = client.delete('/api/v1/participant/session', follow_redirects=False)
        assert missing.status_code == 401
        assert missing.headers.get('www-authenticate') == 'Bearer'

        malformed = client.delete(
            '/api/v1/participant/session',
            headers={'Authorization': 'Bearer'},
            follow_redirects=False,
        )
        assert malformed.status_code == 401
        assert malformed.headers.get('www-authenticate') == 'Bearer'

        invalid = client.delete(
            '/api/v1/participant/session',
            headers={'Authorization': 'Bearer invalid-value'},
            follow_redirects=False,
        )
        assert invalid.status_code == 401
        assert invalid.headers.get('www-authenticate') == 'Bearer'


def test_participant_api_logout_revokes_current_session_and_allows_replacement_exchange():
    from app.models import AuditEvent

    token, _participant_id, _study_id = _create_participant_invitation_for_api('api-auth-logout')
    with client:
        session_one = _exchange_participant_api_session(token)
        assert session_one.status_code == 200
        token_one = session_one.json()['session']['access_token']

        logout = client.delete(
            '/api/v1/participant/session',
            headers={'Authorization': f'Bearer {token_one}'},
            follow_redirects=False,
        )
        assert logout.status_code == 200
        assert logout.headers.get('cache-control') == 'no-store'
        assert logout.json()['revoked'] is True

        revoked_use = client.get(
            '/api/v1/participant/session',
            headers={'Authorization': f'Bearer {token_one}'},
            follow_redirects=False,
        )
        assert revoked_use.status_code == 401
        assert revoked_use.headers.get('www-authenticate') == 'Bearer'

        replacement = _exchange_participant_api_session(token)
        assert replacement.status_code == 200
        assert replacement.json()['session']['access_token'] != token_one

    with SessionLocal() as db:
        event = db.scalar(
            select(AuditEvent)
            .where(AuditEvent.action == 'participant.api_session_revoked')
            .order_by(AuditEvent.id.desc())
        )
        assert event is not None
        assert token_one not in (event.detail or '')


def test_participant_api_exchange_allows_replacement_after_expired_session():
    from app.models import ParticipantInvitation, PublicAuthSession
    from app.participant_api.auth import PARTICIPANT_API_SCOPE
    from app.security import token_hash

    token, _participant_id, _study_id = _create_participant_invitation_for_api('api-auth-expire-replace')
    with client:
        first = _exchange_participant_api_session(token)
        assert first.status_code == 200

    with SessionLocal() as db:
        invitation = db.scalar(
            select(ParticipantInvitation).where(ParticipantInvitation.token_hash == token_hash(token))
        )
        assert invitation is not None
        session_row = db.scalar(
            select(PublicAuthSession).where(
                PublicAuthSession.scope == PARTICIPANT_API_SCOPE,
                PublicAuthSession.participant_invitation_id == invitation.id,
                PublicAuthSession.revoked_at.is_(None),
            )
        )
        assert session_row is not None
        session_row.expires_at = now() - timedelta(minutes=1)
        db.commit()

    with client:
        replacement = _exchange_participant_api_session(token)
        assert replacement.status_code == 200

    with SessionLocal() as db:
        invitation = db.scalar(
            select(ParticipantInvitation).where(ParticipantInvitation.token_hash == token_hash(token))
        )
        active_count = db.scalar(
            select(func.count(PublicAuthSession.id)).where(
                PublicAuthSession.scope == PARTICIPANT_API_SCOPE,
                PublicAuthSession.participant_invitation_id == invitation.id,
                PublicAuthSession.revoked_at.is_(None),
                PublicAuthSession.expires_at > now(),
            )
        )
        assert int(active_count or 0) == 1


def test_participant_api_exchange_validation_rejects_empty_overlong_and_unexpected_fields_without_echoing_token_value():
    overlong_token = 't' * 513

    with client:
        empty = _exchange_participant_api_session_with_payload({'invitation_token': ''})
        assert empty.status_code == 422

        overlong = _exchange_participant_api_session_with_payload({'invitation_token': overlong_token})
        assert overlong.status_code == 422

        with_extra = _exchange_participant_api_session_with_payload(
            {
                'invitation_token': 'abc',
                'unexpected': 'value',
            }
        )
        assert with_extra.status_code == 422

        for response in (empty, overlong, with_extra):
            body_text = response.text
            assert overlong_token not in body_text
            assert '"input"' not in body_text


def test_participant_api_exchange_accepts_ios_android_and_app_version_length_40_device_hint():
    token_ios, _participant_id, _study_id = _create_participant_invitation_for_api('api-auth-device-ios')
    token_android, _participant_id_2, _study_id_2 = _create_participant_invitation_for_api('api-auth-device-android')
    token_len40, _participant_id_3, _study_id_3 = _create_participant_invitation_for_api('api-auth-device-len40')

    with client:
        ios = _exchange_participant_api_session_with_payload(
            {
                'invitation_token': token_ios,
                'device_hint': {
                    'platform': 'ios',
                    'app_version': '1.2.3',
                },
            }
        )
        assert ios.status_code == 200

        android = _exchange_participant_api_session_with_payload(
            {
                'invitation_token': token_android,
                'device_hint': {
                    'platform': 'android',
                    'app_version': '2.0.0',
                },
            }
        )
        assert android.status_code == 200

        len_40 = _exchange_participant_api_session_with_payload(
            {
                'invitation_token': token_len40,
                'device_hint': {
                    'platform': 'ios',
                    'app_version': 'v' * 40,
                },
            }
        )
        assert len_40.status_code == 200


def test_participant_api_exchange_rejects_unsupported_platform_and_overlong_device_version_without_echoing_token():
    invalid_platform_token, _participant_id, _study_id = _create_participant_invitation_for_api('api-auth-device-invalid-platform')
    overlong_version_token, _participant_id_2, _study_id_2 = _create_participant_invitation_for_api('api-auth-device-overlong-version')

    with client:
        invalid_platform = _exchange_participant_api_session_with_payload(
            {
                'invitation_token': invalid_platform_token,
                'device_hint': {
                    'platform': 'windows',
                    'app_version': '1.0.0',
                },
            }
        )
        assert invalid_platform.status_code == 422

        overlong_version = _exchange_participant_api_session_with_payload(
            {
                'invitation_token': overlong_version_token,
                'device_hint': {
                    'platform': 'android',
                    'app_version': 'v' * 41,
                },
            }
        )
        assert overlong_version.status_code == 422

        for response, token in (
            (invalid_platform, invalid_platform_token),
            (overlong_version, overlong_version_token),
        ):
            body_text = response.text
            assert token not in body_text
            assert '"input"' not in body_text


def test_participant_api_session_immediately_invalid_when_invitation_is_revoked_or_expired():
    from app.models import ParticipantInvitation
    from app.security import token_hash

    token, _participant_id, _study_id = _create_participant_invitation_for_api('api-auth-invite-revoked')
    with client:
        exchange = _exchange_participant_api_session(token)
        assert exchange.status_code == 200
        api_token = exchange.json()['session']['access_token']

    with SessionLocal() as db:
        invitation = db.scalar(
            select(ParticipantInvitation).where(ParticipantInvitation.token_hash == token_hash(token))
        )
        assert invitation is not None
        invitation.revoked_at = now()
        db.commit()

    with client:
        revoked = client.get(
            '/api/v1/participant/session',
            headers={'Authorization': f'Bearer {api_token}'},
            follow_redirects=False,
        )
        assert revoked.status_code == 401
        assert revoked.headers.get('www-authenticate') == 'Bearer'

    token_2, _participant_id, _study_id = _create_participant_invitation_for_api('api-auth-invite-expired')
    with client:
        exchange_2 = _exchange_participant_api_session(token_2)
        assert exchange_2.status_code == 200
        api_token_2 = exchange_2.json()['session']['access_token']

    with SessionLocal() as db:
        invitation_2 = db.scalar(
            select(ParticipantInvitation).where(ParticipantInvitation.token_hash == token_hash(token_2))
        )
        assert invitation_2 is not None
        invitation_2.expires_at = now() - timedelta(minutes=1)
        db.commit()

    with client:
        expired = client.get(
            '/api/v1/participant/session',
            headers={'Authorization': f'Bearer {api_token_2}'},
            follow_redirects=False,
        )
        assert expired.status_code == 401
        assert expired.headers.get('www-authenticate') == 'Bearer'


def test_participant_api_active_session_uniqueness_is_enforced_by_database_constraint():
    from sqlalchemy.exc import IntegrityError
    from app.models import ParticipantInvitation, PublicAuthSession
    from app.participant_api.auth import PARTICIPANT_API_SCOPE
    from app.security import new_token, token_hash

    token, _participant_id, _study_id = _create_participant_invitation_for_api('api-auth-db-unique')

    with SessionLocal() as db:
        invitation = db.scalar(
            select(ParticipantInvitation).where(ParticipantInvitation.token_hash == token_hash(token))
        )
        assert invitation is not None

        first_raw = new_token()
        db.add(
            PublicAuthSession(
                scope=PARTICIPANT_API_SCOPE,
                session_hash=token_hash(first_raw),
                participant_invitation_id=invitation.id,
                expires_at=now() + timedelta(hours=1),
            )
        )
        db.flush()

        second_raw = new_token()
        db.add(
            PublicAuthSession(
                scope=PARTICIPANT_API_SCOPE,
                session_hash=token_hash(second_raw),
                participant_invitation_id=invitation.id,
                expires_at=now() + timedelta(hours=1),
            )
        )
        with pytest.raises(IntegrityError):
            db.flush()
        db.rollback()


def test_participant_api_auth_increment_preserves_html_join_study_and_portal_flow():
    token, _participant_id, _study_id = _create_participant_invitation_for_api('api-auth-regression')

    with client:
        landing = client.get(f'/join-study?token={token}', follow_redirects=False)
        assert landing.status_code == 303
        consent = post_with_csrf('/join-study', data={'consent': 'true'}, follow_redirects=False)
        assert consent.status_code == 303
        assert consent.headers['location'] == '/participant-portal'
        portal = client.get('/participant-portal')
        assert portal.status_code == 200


def test_web_consent_issues_hashed_one_time_app_code_without_exposing_it_in_audit(caplog):
    from app.models import AuditEvent, ParticipantAppAccessCode
    from app.security import token_hash

    token, _participant_id, _study_id = _create_participant_invitation_for_api('app-access-code')
    with client:
        assert client.get(f'/join-study?token={token}', follow_redirects=False).status_code == 303
        assert post_with_csrf('/join-study', data={'consent': 'true'}, follow_redirects=False).status_code == 303
        code_page = post_with_csrf('/participant-portal/app-access-code', follow_redirects=False)
        assert code_page.status_code == 200
        match = re.search(r'CC-(?:[0-9A-F]{4}-){3}[0-9A-F]{4}', code_page.text)
        assert match is not None
        raw_code = match.group(0)

        exchanged = _exchange_participant_api_session(raw_code)
        assert exchanged.status_code == 200
        assert exchanged.json()['next_action'] == 'portal'
        replay = _exchange_participant_api_session(raw_code)
        assert replay.status_code == 400
        assert raw_code not in replay.text

    with SessionLocal() as db:
        row = db.scalar(select(ParticipantAppAccessCode).order_by(ParticipantAppAccessCode.id.desc()))
        assert row is not None
        assert row.code_hash == token_hash(re.sub(r'[\s-]+', '', raw_code).upper())
        assert raw_code not in row.code_hash
        assert row.redeemed_at is not None
        audit_text = ' '.join(
            f'{item.action} {item.detail}'
            for item in db.scalars(select(AuditEvent)).all()
        )
        assert raw_code not in audit_text
    assert raw_code not in caplog.text


def test_access_logging_redacts_raw_invitation_tokens():
    from app.main import SensitiveAccessLogFilter

    record = logging.LogRecord(
        name="uvicorn.access",
        level=logging.INFO,
        pathname=__file__,
        lineno=1,
        msg='%s - "%s %s HTTP/%s" %d',
        args=(
            "127.0.0.1:12345",
            "GET",
            "/join-study?token=raw-token-must-not-appear&safe=value",
            "1.1",
            303,
        ),
        exc_info=None,
    )

    assert SensitiveAccessLogFilter().filter(record) is True
    rendered = record.getMessage()
    assert "raw-token-must-not-appear" not in rendered
    assert "token=[REDACTED]&safe=value" in rendered


def test_database_exceptions_hide_bound_parameters():
    from sqlalchemy.exc import StatementError
    from app.db import engine

    sensitive_body = 'controller-supplied consent document content'
    error = StatementError(
        'Database operation failed.',
        'INSERT INTO study_consent_documents (body) VALUES (:body)',
        {'body': sensitive_body},
        RuntimeError('database rejected the operation'),
        hide_parameters=engine.hide_parameters,
    )

    assert engine.hide_parameters is True
    assert sensitive_body not in str(error)
    assert 'INSERT INTO study_consent_documents' in str(error)


def test_participant_api_studies_requires_valid_bearer_and_returns_www_authenticate_header():
    token, _participant_id, _study_id = _create_participant_invitation_for_api('api-studies-auth')

    with client:
        exchange = _exchange_participant_api_session(token)
        assert exchange.status_code == 200

        missing = client.get('/api/v1/participant/studies', follow_redirects=False)
        assert missing.status_code == 401
        assert missing.headers.get('www-authenticate') == 'Bearer'

        malformed = client.get(
            '/api/v1/participant/studies',
            headers={'Authorization': 'Bearer'},
            follow_redirects=False,
        )
        assert malformed.status_code == 401
        assert malformed.headers.get('www-authenticate') == 'Bearer'

        invalid = client.get(
            '/api/v1/participant/studies',
            headers={'Authorization': 'Bearer invalid-value'},
            follow_redirects=False,
        )
        assert invalid.status_code == 401
        assert invalid.headers.get('www-authenticate') == 'Bearer'


def test_participant_api_studies_rejects_unaccepted_invitation_with_forbidden():
    token, _participant_id, _study_id = _create_participant_invitation_for_api('api-studies-forbidden')

    with client:
        exchange = _exchange_participant_api_session(token)
        assert exchange.status_code == 200
        api_token = exchange.json()['session']['access_token']

        studies = client.get(
            '/api/v1/participant/studies',
            headers={'Authorization': f'Bearer {api_token}'},
            follow_redirects=False,
        )
        assert studies.status_code == 403


def test_participant_api_studies_returns_scoped_contract_shape_and_no_store_header():
    token, participant_id, study_id = _create_participant_invitation_for_api('api-studies-success')

    with client:
        consent = client.get(f'/join-study?token={token}', follow_redirects=False)
        assert consent.status_code == 303
        accepted = post_with_csrf('/join-study', data={'consent': 'true'}, follow_redirects=False)
        assert accepted.status_code == 303

        exchange = _exchange_participant_api_session(token)
        assert exchange.status_code == 200
        api_token = exchange.json()['session']['access_token']

        studies = client.get(
            '/api/v1/participant/studies?limit=10',
            headers={'Authorization': f'Bearer {api_token}'},
            follow_redirects=False,
        )
        assert studies.status_code == 200
        assert studies.headers.get('cache-control') == 'no-store'
        body = studies.json()
        assert list(body.keys()) == ['data', 'pagination']
        assert isinstance(body['data'], list)
        assert len(body['data']) == 1
        item = body['data'][0]
        assert item['study_id'] == study_id
        assert item['enrolled'] is True
        assert item['title']
        assert item['status']
        assert item['methodology']
        assert body['pagination'] == {
            'cursor': None,
            'next_cursor': None,
            'limit': 10,
            'has_more': False,
        }
        assert item.get('participant_id') is None
        assert participant_id > 0


def test_participant_api_studies_rejects_withdrawn_consent_even_when_invitation_was_accepted():
    from app.models import Participant

    token, participant_id, _study_id = _create_participant_invitation_for_api('api-studies-consent-withdrawn')

    with client:
        consent = client.get(f'/join-study?token={token}', follow_redirects=False)
        assert consent.status_code == 303
        accepted = post_with_csrf('/join-study', data={'consent': 'true'}, follow_redirects=False)
        assert accepted.status_code == 303

        exchange = _exchange_participant_api_session(token)
        assert exchange.status_code == 200
        api_token = exchange.json()['session']['access_token']

    with SessionLocal() as db:
        participant_row = db.get(Participant, participant_id)
        assert participant_row is not None
        participant_row.consent_status = 'withdrawn'
        db.commit()

    with client:
        denied = client.get(
            '/api/v1/participant/studies',
            headers={'Authorization': f'Bearer {api_token}'},
            follow_redirects=False,
        )
        assert denied.status_code == 403
        assert denied.json() == {'detail': 'Participant consent is no longer active.'}


def test_participant_api_activities_requires_valid_bearer_and_returns_www_authenticate_header():
    token, _participant_id, _study_id = _create_participant_invitation_for_api('api-activities-auth')

    with client:
        exchange = _exchange_participant_api_session(token)
        assert exchange.status_code == 200

        missing = client.get('/api/v1/participant/activities', follow_redirects=False)
        assert missing.status_code == 401
        assert missing.headers.get('www-authenticate') == 'Bearer'

        malformed = client.get(
            '/api/v1/participant/activities',
            headers={'Authorization': 'Bearer'},
            follow_redirects=False,
        )
        assert malformed.status_code == 401
        assert malformed.headers.get('www-authenticate') == 'Bearer'

        invalid = client.get(
            '/api/v1/participant/activities',
            headers={'Authorization': 'Bearer invalid-value'},
            follow_redirects=False,
        )
        assert invalid.status_code == 401
        assert invalid.headers.get('www-authenticate') == 'Bearer'


def test_participant_api_activities_rejects_unaccepted_invitation_with_forbidden():
    token, _participant_id, _study_id = _create_participant_invitation_for_api('api-activities-forbidden')

    with client:
        exchange = _exchange_participant_api_session(token)
        assert exchange.status_code == 200
        api_token = exchange.json()['session']['access_token']

        activities = client.get(
            '/api/v1/participant/activities',
            headers={'Authorization': f'Bearer {api_token}'},
            follow_redirects=False,
        )
        assert activities.status_code == 403


def test_participant_api_activities_returns_scoped_activity_list_with_availability_and_response_summary():
    from app.models import Activity

    token, _participant_id, study_id = _create_participant_invitation_for_api('api-activities-success')

    with client:
        landing = client.get(f'/join-study?token={token}', follow_redirects=False)
        assert landing.status_code == 303
        consent = post_with_csrf('/join-study', data={'consent': 'true'}, follow_redirects=False)
        assert consent.status_code == 303

        exchange = _exchange_participant_api_session(token)
        assert exchange.status_code == 200
        api_token = exchange.json()['session']['access_token']

        with SessionLocal() as db:
            first_activity = db.scalar(
                select(Activity)
                .where(Activity.study_id == study_id)
                .order_by(Activity.position.asc(), Activity.id.asc())
            )
            assert first_activity is not None
            activity_id = first_activity.id

        draft = post_with_csrf(
            f'/participant-portal/activity/{activity_id}',
            data={'action': 'draft', 'answer': 'draft answer'},
            follow_redirects=False,
        )
        assert draft.status_code == 303

        activities = client.get(
            f'/api/v1/participant/activities?study_id={study_id}',
            headers={'Authorization': f'Bearer {api_token}'},
            follow_redirects=False,
        )
        assert activities.status_code == 200
        assert activities.headers.get('cache-control') == 'no-store'

        body = activities.json()
        assert list(body.keys()) == ['data']
        assert isinstance(body['data'], list)
        assert len(body['data']) >= 1

        first = body['data'][0]
        assert first['activity_id'] == activity_id
        assert first['title']
        assert first['activity_type']
        assert isinstance(first['required'], bool)
        assert isinstance(first['position'], int)
        assert first['availability']['status'] in {'open', 'upcoming', 'closed'}
        assert first['availability']['release_at'] is None or isinstance(first['availability']['release_at'], str)
        assert first['availability']['due_at'] is None or isinstance(first['availability']['due_at'], str)
        assert first['response']['status'] == 'draft'
        assert first['response']['submitted_at'] is None
        assert isinstance(first['response']['updated_at'], str)

        out_of_scope = client.get(
            '/api/v1/participant/activities?study_id=999999',
            headers={'Authorization': f'Bearer {api_token}'},
            follow_redirects=False,
        )
        assert out_of_scope.status_code == 403


def test_participant_api_activities_rejects_withdrawn_consent_even_when_invitation_was_accepted():
    from app.models import Participant

    token, participant_id, _study_id = _create_participant_invitation_for_api('api-activities-consent-withdrawn')

    with client:
        landing = client.get(f'/join-study?token={token}', follow_redirects=False)
        assert landing.status_code == 303
        consent = post_with_csrf('/join-study', data={'consent': 'true'}, follow_redirects=False)
        assert consent.status_code == 303

        exchange = _exchange_participant_api_session(token)
        assert exchange.status_code == 200
        api_token = exchange.json()['session']['access_token']

    with SessionLocal() as db:
        participant_row = db.get(Participant, participant_id)
        assert participant_row is not None
        participant_row.consent_status = 'withdrawn'
        db.commit()

    with client:
        denied = client.get(
            '/api/v1/participant/activities',
            headers={'Authorization': f'Bearer {api_token}'},
            follow_redirects=False,
        )
        assert denied.status_code == 403
        assert denied.json() == {'detail': 'Participant consent is no longer active.'}


def test_participant_api_activities_rejects_when_participant_not_enrolled_in_invitation_study():
    from app.models import StudyEnrolment

    token, participant_id, study_id = _create_participant_invitation_for_api('api-activities-no-enrolment')

    with client:
        landing = client.get(f'/join-study?token={token}', follow_redirects=False)
        assert landing.status_code == 303
        consent = post_with_csrf('/join-study', data={'consent': 'true'}, follow_redirects=False)
        assert consent.status_code == 303

        exchange = _exchange_participant_api_session(token)
        assert exchange.status_code == 200
        api_token = exchange.json()['session']['access_token']

    with SessionLocal() as db:
        enrolment = db.scalar(
            select(StudyEnrolment).where(
                StudyEnrolment.study_id == study_id,
                StudyEnrolment.participant_id == participant_id,
            )
        )
        assert enrolment is not None
        db.delete(enrolment)
        db.commit()

    with client:
        denied = client.get(
            '/api/v1/participant/activities',
            headers={'Authorization': f'Bearer {api_token}'},
            follow_redirects=False,
        )
        assert denied.status_code == 403
        assert denied.json() == {'detail': 'Participant is not enrolled in this study.'}


def test_participant_api_activity_detail_requires_bearer_challenge():
    context = _prepare_participant_api_activity_response_context('api-activity-detail-auth')

    with client:
        missing = client.get(
            f"/api/v1/participant/activities/{context['activity_id']}",
            follow_redirects=False,
        )
        assert missing.status_code == 401
        assert missing.headers.get('www-authenticate') == 'Bearer'

        invalid = client.get(
            f"/api/v1/participant/activities/{context['activity_id']}",
            headers={'Authorization': 'Bearer invalid-token'},
            follow_redirects=False,
        )
        assert invalid.status_code == 401
        assert invalid.headers.get('www-authenticate') == 'Bearer'


def test_participant_api_activity_detail_cookie_only_does_not_authenticate_and_html_accept_stays_json():
    context = _prepare_participant_api_activity_response_context('api-activity-detail-cookie-only')

    with client:
        landing = client.get(f"/join-study?token={context['token']}", follow_redirects=False)
        assert landing.status_code == 303

        cookie_only = client.get(
            f"/api/v1/participant/activities/{context['activity_id']}",
            follow_redirects=False,
        )
        assert cookie_only.status_code == 401
        assert cookie_only.headers.get('www-authenticate') == 'Bearer'

        html_accept = client.get(
            f"/api/v1/participant/activities/{context['activity_id']}",
            headers={'Accept': 'text/html'},
            follow_redirects=False,
        )
        assert html_accept.status_code == 401
        assert html_accept.headers.get('www-authenticate') == 'Bearer'
        assert html_accept.headers.get('content-type', '').startswith('application/json')
        assert 'csrf_session=' not in (html_accept.headers.get('set-cookie') or '')


def test_participant_api_activity_detail_returns_contract_shape_and_read_after_write_projection():
    from app.models import ActivityResponse

    context = _prepare_participant_api_activity_response_context('api-activity-detail-shape')

    with client:
        initial = client.get(
            f"/api/v1/participant/activities/{context['activity_id']}",
            headers={'Authorization': f"Bearer {context['api_token']}"},
            follow_redirects=False,
        )
        assert initial.status_code == 200
        assert initial.headers.get('cache-control') == 'no-store'
        initial_body = initial.json()
        assert list(initial_body.keys()) == ['activity']
        assert initial_body['activity']['activity_id'] == context['activity_id']
        assert initial_body['activity']['title']
        assert initial_body['activity']['activity_type']
        assert initial_body['activity']['activity_type'] in {
            'short_text', 'long_text', 'single_choice', 'multiple_choice', 'rating',
            'slider', 'photo', 'audio', 'video', 'gps', 'ranking', 'file'
        }
        assert 'options' not in initial_body['activity']
        assert isinstance(initial_body['activity']['required'], bool)
        assert isinstance(initial_body['activity']['position'], int)
        assert initial_body['activity']['availability']['status'] in {'open', 'upcoming', 'closed'}
        assert initial_body['activity']['availability']['release_at'] is None or isinstance(initial_body['activity']['availability']['release_at'], str)
        assert initial_body['activity']['availability']['due_at'] is None or isinstance(initial_body['activity']['availability']['due_at'], str)
        assert 'response' not in initial_body

        drafted = client.put(
            f"/api/v1/participant/activities/{context['activity_id']}/draft",
            json={'answer': 'draft detail answer', 'choices': ['alpha']},
            headers={'Authorization': f"Bearer {context['api_token']}"},
            follow_redirects=False,
        )
        assert drafted.status_code == 200

        with_draft = client.get(
            f"/api/v1/participant/activities/{context['activity_id']}",
            headers={'Authorization': f"Bearer {context['api_token']}"},
            follow_redirects=False,
        )
        assert with_draft.status_code == 200
        draft_body = with_draft.json()
        assert draft_body['response']['status'] == 'draft'
        assert draft_body['response']['value']['answer'] == 'draft detail answer'
        assert draft_body['response']['value']['choices'] == ['alpha']
        assert 'evidence_id' not in draft_body['response']['value']
        assert 'scan_status' not in draft_body['response']['value']
        assert draft_body['response'].get('submitted_at') is None
        assert isinstance(draft_body['response']['updated_at'], str)

        submitted = client.post(
            f"/api/v1/participant/activities/{context['activity_id']}/submit",
            json={'answer': 'submitted detail answer', 'choices': ['beta']},
            headers={'Authorization': f"Bearer {context['api_token']}"},
            follow_redirects=False,
        )
        assert submitted.status_code == 200

        with_submitted = client.get(
            f"/api/v1/participant/activities/{context['activity_id']}",
            headers={'Authorization': f"Bearer {context['api_token']}"},
            follow_redirects=False,
        )
        assert with_submitted.status_code == 200
        submitted_body = with_submitted.json()
        assert submitted_body['response']['status'] == 'submitted'
        assert submitted_body['response']['value']['answer'] == 'submitted detail answer'
        assert submitted_body['response']['value']['choices'] == ['beta']
        assert isinstance(submitted_body['response']['submitted_at'], str)
        assert isinstance(submitted_body['response']['updated_at'], str)

    with SessionLocal() as db:
        row = db.scalar(
            select(ActivityResponse).where(
                ActivityResponse.activity_id == context['activity_id'],
                ActivityResponse.participant_id == context['participant_id'],
            )
        )
        assert row is not None
        payload = json.loads(row.value_json or '{}')
        payload['evidence_id'] = 123
        row.value_json = json.dumps(payload)
        db.commit()

    with client:
        with_evidence_reference = client.get(
            f"/api/v1/participant/activities/{context['activity_id']}",
            headers={'Authorization': f"Bearer {context['api_token']}"},
            follow_redirects=False,
        )
        assert with_evidence_reference.status_code == 200
        evidence_body = with_evidence_reference.json()
        assert evidence_body['response']['value']['evidence_id'] == 123
        assert 'scan_status' not in evidence_body['response']['value']
        assert 'scan_detail' not in evidence_body['response']['value']


def test_participant_api_activity_detail_exposes_choice_options_only_for_choice_activities_and_preserves_ordering():
    from app.models import Activity

    context = _prepare_participant_api_activity_response_context('api-activity-detail-choice-options')

    with SessionLocal() as db:
        base_row = db.get(Activity, context['activity_id'])
        assert base_row is not None

        single_row = Activity(
            organisation_id=base_row.organisation_id,
            study_id=base_row.study_id,
            title='Travel mode',
            prompt='Choose one option.',
            activity_type='single_choice',
            options_json=json.dumps(['Bus', 'Train', 'Walk']),
            position=base_row.position + 10,
            required=True,
            release_offset_days=0,
            due_offset_days=None,
        )
        multiple_row = Activity(
            organisation_id=base_row.organisation_id,
            study_id=base_row.study_id,
            title='Street issues',
            prompt='Choose all that apply.',
            activity_type='multiple_choice',
            options_json=json.dumps(['Lighting', 'Crossing', 'Pavement width']),
            position=base_row.position + 11,
            required=True,
            release_offset_days=0,
            due_offset_days=None,
        )
        db.add(single_row)
        db.add(multiple_row)
        db.flush()
        single_activity_id = single_row.id
        multiple_activity_id = multiple_row.id
        db.commit()

    with client:
        single_detail = client.get(
            f"/api/v1/participant/activities/{single_activity_id}",
            headers={'Authorization': f"Bearer {context['api_token']}"},
            follow_redirects=False,
        )
        assert single_detail.status_code == 200
        single_body = single_detail.json()
        assert single_body['activity']['activity_type'] == 'single_choice'
        assert single_body['activity']['options'] == ['Bus', 'Train', 'Walk']
        assert 'response' not in single_body

        multiple_detail = client.get(
            f"/api/v1/participant/activities/{multiple_activity_id}",
            headers={'Authorization': f"Bearer {context['api_token']}"},
            follow_redirects=False,
        )
        assert multiple_detail.status_code == 200
        multiple_body = multiple_detail.json()
        assert multiple_body['activity']['activity_type'] == 'multiple_choice'
        assert multiple_body['activity']['options'] == ['Lighting', 'Crossing', 'Pavement width']
        assert 'response' not in multiple_body


def test_participant_website_renders_structured_choice_controls_and_preserves_ordered_responses():
    from app.models import Activity, ActivityResponse

    context = _prepare_participant_api_activity_response_context('website-structured-choices')
    with SessionLocal() as db:
        base_row = db.get(Activity, context['activity_id'])
        assert base_row is not None
        rows = [
            Activity(
                organisation_id=base_row.organisation_id,
                study_id=base_row.study_id,
                title='Primary travel mode',
                prompt='Choose one.',
                activity_type='single_choice',
                options_json=json.dumps(['Bus', 'Train', 'Walk']),
                position=base_row.position + 20,
                required=True,
            ),
            Activity(
                organisation_id=base_row.organisation_id,
                study_id=base_row.study_id,
                title='Street priorities',
                prompt='Choose any that apply.',
                activity_type='multiple_choice',
                options_json=json.dumps(['Lighting', 'Crossing', 'Seating']),
                position=base_row.position + 21,
                required=True,
            ),
            Activity(
                organisation_id=base_row.organisation_id,
                study_id=base_row.study_id,
                title='Rank improvements',
                prompt='Put these in order.',
                activity_type='ranking',
                options_json=json.dumps(['Lighting', 'Crossing', 'Seating']),
                position=base_row.position + 22,
                required=True,
            ),
        ]
        db.add_all(rows)
        db.flush()
        single_id, multiple_id, ranking_id = [row.id for row in rows]
        db.commit()

    with client:
        portal = client.get('/participant-portal', follow_redirects=False)
        assert portal.status_code == 200
        assert f'action="/participant-portal/activity/{single_id}"' in portal.text
        assert 'type="radio" name="choices" value="Bus"' in portal.text
        assert 'type="checkbox" name="choices" value="Lighting"' in portal.text
        assert f'id="rank-{ranking_id}-0" name="choices"' in portal.text
        assert 'Rank every option, with your first choice at the top' in portal.text

        invalid_single = post_with_csrf(
            f'/participant-portal/activity/{single_id}',
            data={'action': 'submit', 'choices': ['Bus', 'Train']},
            follow_redirects=False,
        )
        assert invalid_single.status_code == 400
        assert invalid_single.json() == {'detail': 'Select one option only.'}

        multiple = post_with_csrf(
            f'/participant-portal/activity/{multiple_id}',
            data={'action': 'submit', 'choices': ['Lighting', 'Seating']},
            follow_redirects=False,
        )
        assert multiple.status_code == 303

        ranking_draft = post_with_csrf(
            f'/participant-portal/activity/{ranking_id}',
            data={'action': 'draft', 'choices': ['Crossing', 'Lighting']},
            follow_redirects=False,
        )
        assert ranking_draft.status_code == 303
        draft_portal = client.get('/participant-portal')
        assert '<option value="Crossing" selected>Crossing</option>' in draft_portal.text
        assert '<option value="Lighting" selected>Lighting</option>' in draft_portal.text

        incomplete_ranking = post_with_csrf(
            f'/participant-portal/activity/{ranking_id}',
            data={'action': 'submit', 'choices': ['Crossing', 'Lighting']},
            follow_redirects=False,
        )
        assert incomplete_ranking.status_code == 400
        assert incomplete_ranking.json() == {'detail': 'Rank every option before submitting.'}

        complete_ranking = post_with_csrf(
            f'/participant-portal/activity/{ranking_id}',
            data={'action': 'submit', 'choices': ['Crossing', 'Lighting', 'Seating']},
            follow_redirects=False,
        )
        assert complete_ranking.status_code == 303
        submitted_portal = client.get('/participant-portal')
        assert '<ol class="submitted-choices">' in submitted_portal.text

    with SessionLocal() as db:
        multiple_response = db.scalar(
            select(ActivityResponse).where(
                ActivityResponse.activity_id == multiple_id,
                ActivityResponse.participant_id == context['participant_id'],
            )
        )
        ranking_response = db.scalar(
            select(ActivityResponse).where(
                ActivityResponse.activity_id == ranking_id,
                ActivityResponse.participant_id == context['participant_id'],
            )
        )
        assert multiple_response is not None
        assert json.loads(multiple_response.value_json)['choices'] == ['Lighting', 'Seating']
        assert ranking_response is not None
        assert json.loads(ranking_response.value_json)['choices'] == ['Crossing', 'Lighting', 'Seating']


def test_participant_api_validates_choice_membership_uniqueness_and_complete_rankings():
    from app.models import Activity, ActivityResponse

    context = _prepare_participant_api_activity_response_context('api-structured-choices')
    with SessionLocal() as db:
        base_row = db.get(Activity, context['activity_id'])
        assert base_row is not None
        ranking = Activity(
            organisation_id=base_row.organisation_id,
            study_id=base_row.study_id,
            title='Rank transport options',
            prompt='Rank every option.',
            activity_type='ranking',
            options_json=json.dumps(['Bus', 'Train', 'Walk']),
            position=base_row.position + 30,
            required=True,
        )
        db.add(ranking)
        db.flush()
        ranking_id = ranking.id
        db.commit()

    headers = {'Authorization': f"Bearer {context['api_token']}"}
    with client:
        detail = client.get(
            f'/api/v1/participant/activities/{ranking_id}',
            headers=headers,
            follow_redirects=False,
        )
        assert detail.status_code == 200
        assert detail.json()['activity']['options'] == ['Bus', 'Train', 'Walk']

        unknown = client.put(
            f'/api/v1/participant/activities/{ranking_id}/draft',
            json={'choices': ['Bus', 'Ferry']},
            headers=headers,
            follow_redirects=False,
        )
        assert unknown.status_code == 400
        assert unknown.json() == {'detail': 'The response contains an option that is not available.'}

        duplicate = client.put(
            f'/api/v1/participant/activities/{ranking_id}/draft',
            json={'choices': ['Bus', 'Bus']},
            headers=headers,
            follow_redirects=False,
        )
        assert duplicate.status_code == 400
        assert duplicate.json() == {'detail': 'Each option may only be selected once.'}

        draft = client.put(
            f'/api/v1/participant/activities/{ranking_id}/draft',
            json={'choices': ['Train', 'Bus']},
            headers=headers,
            follow_redirects=False,
        )
        assert draft.status_code == 200

        incomplete = client.post(
            f'/api/v1/participant/activities/{ranking_id}/submit',
            json={'choices': ['Train', 'Bus']},
            headers=headers,
            follow_redirects=False,
        )
        assert incomplete.status_code == 400
        assert incomplete.json() == {'detail': 'Rank every option before submitting.'}

        submitted = client.post(
            f'/api/v1/participant/activities/{ranking_id}/submit',
            json={'choices': ['Train', 'Bus', 'Walk']},
            headers=headers,
            follow_redirects=False,
        )
        assert submitted.status_code == 200

    with SessionLocal() as db:
        response = db.scalar(
            select(ActivityResponse).where(
                ActivityResponse.activity_id == ranking_id,
                ActivityResponse.participant_id == context['participant_id'],
            )
        )
        assert response is not None
        assert response.status == 'submitted'
        assert json.loads(response.value_json)['choices'] == ['Train', 'Bus', 'Walk']


def test_participant_api_exposes_and_enforces_authoritative_rating_and_slider_scale():
    from app.models import Activity, ActivityResponse

    context = _prepare_participant_api_activity_response_context('api-rating-scale')
    with SessionLocal() as db:
        base_row = db.get(Activity, context['activity_id'])
        assert base_row is not None
        rows = [
            Activity(
                organisation_id=base_row.organisation_id,
                study_id=base_row.study_id,
                title='Neighbourhood rating',
                prompt='Choose a rating.',
                activity_type='rating',
                position=base_row.position + 31,
                required=True,
            ),
            Activity(
                organisation_id=base_row.organisation_id,
                study_id=base_row.study_id,
                title='Confidence slider',
                prompt='Choose a value.',
                activity_type='slider',
                position=base_row.position + 32,
                required=True,
            ),
        ]
        db.add_all(rows)
        db.flush()
        rating_id, slider_id = [row.id for row in rows]
        db.commit()

    headers = {'Authorization': f"Bearer {context['api_token']}"}
    expected = [str(value) for value in range(1, 11)]
    with client:
        activities = client.get('/api/v1/participant/activities', headers=headers)
        assert activities.status_code == 200
        by_id = {row['activity_id']: row for row in activities.json()['data']}
        assert by_id[rating_id]['options'] == expected
        assert by_id[slider_id]['options'] == expected

        portal = client.get('/api/v1/participant/portal', headers=headers)
        portal_by_id = {row['activity_id']: row for row in portal.json()['activities']}
        assert portal_by_id[rating_id]['options'] == expected

        invalid = client.post(
            f'/api/v1/participant/activities/{rating_id}/submit',
            json={'answer': '11'},
            headers=headers,
        )
        assert invalid.status_code == 400
        assert invalid.json() == {'detail': 'The rating is outside the available range.'}

        wrong_shape = client.post(
            f'/api/v1/participant/activities/{rating_id}/submit',
            json={'choices': ['5']},
            headers=headers,
        )
        assert wrong_shape.status_code == 400
        assert wrong_shape.json() == {'detail': 'Rating activities must use one available value.'}

        submitted = client.post(
            f'/api/v1/participant/activities/{rating_id}/submit',
            json={'answer': '7'},
            headers=headers,
        )
        assert submitted.status_code == 200

    with SessionLocal() as db:
        response = db.scalar(
            select(ActivityResponse).where(
                ActivityResponse.activity_id == rating_id,
                ActivityResponse.participant_id == context['participant_id'],
            )
        )
        assert response is not None
        assert json.loads(response.value_json) == {'answer': '7', 'choices': []}


def test_required_gps_activity_accepts_structured_location_without_text_answer():
    from app.models import Activity, ActivityResponse

    context = _prepare_participant_api_activity_response_context('api-gps-activity')
    with SessionLocal() as db:
        base_row = db.get(Activity, context['activity_id'])
        assert base_row is not None
        text_with_optional_location = Activity(
            organisation_id=base_row.organisation_id,
            study_id=base_row.study_id,
            title='Located reflection',
            prompt='Share a reflection and optionally its location.',
            activity_type='long_text',
            position=base_row.position + 32,
            required=True,
            allow_participant_location=True,
        )
        gps = Activity(
            organisation_id=base_row.organisation_id,
            study_id=base_row.study_id,
            title='Current place',
            prompt='Share your current location.',
            activity_type='gps',
            position=base_row.position + 33,
            required=True,
            allow_participant_location=False,
        )
        db.add_all([text_with_optional_location, gps])
        db.flush()
        text_activity_id = text_with_optional_location.id
        gps_id = gps.id
        db.commit()

    headers = {'Authorization': f"Bearer {context['api_token']}"}
    location = {
        'latitude': 51.5074,
        'longitude': -0.1278,
        'accuracy_metres': 12.5,
        'source': 'device',
        'captured_at': datetime.now(timezone.utc).isoformat(),
    }
    with client:
        optional_location_only = client.post(
            f'/api/v1/participant/activities/{text_activity_id}/submit',
            json={'location': location},
            headers=headers,
        )
        assert optional_location_only.status_code == 400
        assert optional_location_only.json() == {'detail': 'A response is required.'}

        detail = client.get(f'/api/v1/participant/activities/{gps_id}', headers=headers)
        assert detail.status_code == 200
        assert detail.json()['activity']['allow_participant_location'] is True

        missing = client.post(
            f'/api/v1/participant/activities/{gps_id}/submit',
            json={'answer': ''},
            headers=headers,
        )
        assert missing.status_code == 400

        submitted = client.post(
            f'/api/v1/participant/activities/{gps_id}/submit',
            json={'location': location},
            headers=headers,
        )
        assert submitted.status_code == 200

    with SessionLocal() as db:
        response = db.scalar(
            select(ActivityResponse).where(
                ActivityResponse.activity_id == gps_id,
                ActivityResponse.participant_id == context['participant_id'],
            )
        )
        assert response is not None
        assert response.location_latitude == 51.5074


def test_participant_api_activity_detail_enforces_scope_consent_enrolment_and_path_constraints():
    from app.models import Activity, Organisation, Participant, Project, Study, StudyEnrolment, User

    context = _prepare_participant_api_activity_response_context('api-activity-detail-scope')

    with SessionLocal() as db:
        scoped_activity = db.get(Activity, context['activity_id'])
        assert scoped_activity is not None
        scoped_study = db.get(Study, context['study_id'])
        assert scoped_study is not None

        second_study = Study(
            organisation_id=scoped_study.organisation_id,
            project_id=scoped_study.project_id,
            title='Detail out of scope study',
            code=unique_value('DETAIL-OOS').upper(),
            description='Out-of-scope study for detail endpoint',
            methodology=scoped_study.methodology,
            status=scoped_study.status,
            created_by_id=scoped_study.created_by_id,
        )
        db.add(second_study)
        db.flush()
        second_activity = Activity(
            organisation_id=scoped_activity.organisation_id,
            study_id=second_study.id,
            title='Detail out of scope activity',
            prompt='Should not be visible',
            activity_type='long_text',
            required=True,
            position=1,
            release_offset_days=0,
            due_offset_days=None,
        )
        db.add(second_activity)

        owner = db.scalar(select(User).where(User.organisation_id == scoped_study.organisation_id).order_by(User.id.asc()))
        assert owner is not None
        other_org = Organisation(name=unique_value('Detail Other Org'), slug=unique_value('detail-other-org').lower())
        db.add(other_org)
        db.flush()
        other_project = Project(
            organisation_id=other_org.id,
            title='Other org project',
            code=unique_value('DETOTHPROJ').upper(),
            description='Other org project',
            status='active',
            created_by_id=owner.id,
        )
        db.add(other_project)
        db.flush()
        other_study = Study(
            organisation_id=other_org.id,
            project_id=other_project.id,
            title='Other org study',
            code=unique_value('DETOTHSTD').upper(),
            description='Other org study',
            methodology='diary',
            status='active',
            created_by_id=owner.id,
        )
        db.add(other_study)
        db.flush()
        other_activity = Activity(
            organisation_id=other_org.id,
            study_id=other_study.id,
            title='Other org activity',
            prompt='Should not be visible',
            activity_type='long_text',
            required=True,
            position=1,
            release_offset_days=0,
            due_offset_days=None,
        )
        db.add(other_activity)
        db.commit()
        out_of_scope_activity_id = second_activity.id
        cross_org_activity_id = other_activity.id

    with client:
        out_of_scope = client.get(
            f"/api/v1/participant/activities/{out_of_scope_activity_id}",
            headers={'Authorization': f"Bearer {context['api_token']}"},
            follow_redirects=False,
        )
        assert out_of_scope.status_code == 404

        cross_org = client.get(
            f"/api/v1/participant/activities/{cross_org_activity_id}",
            headers={'Authorization': f"Bearer {context['api_token']}"},
            follow_redirects=False,
        )
        assert cross_org.status_code == 404

        invalid_path = client.get(
            '/api/v1/participant/activities/0',
            headers={'Authorization': f"Bearer {context['api_token']}"},
            follow_redirects=False,
        )
        assert invalid_path.status_code == 422

    with SessionLocal() as db:
        participant_row = db.get(Participant, context['participant_id'])
        assert participant_row is not None
        participant_row.consent_status = 'withdrawn'
        db.commit()

    with client:
        withdrawn = client.get(
            f"/api/v1/participant/activities/{context['activity_id']}",
            headers={'Authorization': f"Bearer {context['api_token']}"},
            follow_redirects=False,
        )
        assert withdrawn.status_code == 403
        assert withdrawn.json() == {'detail': 'Participant consent is no longer active.'}

    with SessionLocal() as db:
        participant_row = db.get(Participant, context['participant_id'])
        assert participant_row is not None
        participant_row.consent_status = 'granted'
        enrolment = db.scalar(
            select(StudyEnrolment).where(
                StudyEnrolment.study_id == context['study_id'],
                StudyEnrolment.participant_id == context['participant_id'],
            )
        )
        assert enrolment is not None
        db.delete(enrolment)
        db.commit()

    with client:
        not_enrolled = client.get(
            f"/api/v1/participant/activities/{context['activity_id']}",
            headers={'Authorization': f"Bearer {context['api_token']}"},
            follow_redirects=False,
        )
        assert not_enrolled.status_code == 403
        assert not_enrolled.json() == {'detail': 'Participant is not enrolled in this study.'}


def _prepare_participant_api_activity_response_context(email_suffix: str):
    from app.models import Activity, Participant, ParticipantInvitation

    token, participant_id, study_id = _create_participant_invitation_for_api(email_suffix)

    with client:
        landing = client.get(f'/join-study?token={token}', follow_redirects=False)
        assert landing.status_code == 303
        consent = post_with_csrf('/join-study', data={'consent': 'true'}, follow_redirects=False)
        assert consent.status_code == 303

        exchange = _exchange_participant_api_session(token)
        assert exchange.status_code == 200
        api_token = exchange.json()['session']['access_token']

    with SessionLocal() as db:
        activity_row = db.scalar(
            select(Activity)
            .where(Activity.study_id == study_id)
            .order_by(Activity.position.asc(), Activity.id.asc())
        )
        assert activity_row is not None
        activity_id = activity_row.id
        participant_row = db.get(Participant, participant_id)
        invitation_row = db.scalar(
            select(ParticipantInvitation).where(
                ParticipantInvitation.participant_id == participant_id,
                ParticipantInvitation.study_id == study_id,
            )
        )
        assert participant_row is not None
        assert invitation_row is not None

    return {
        'token': token,
        'api_token': api_token,
        'participant_id': participant_id,
        'study_id': study_id,
        'activity_id': activity_id,
        'organisation_id': participant_row.organisation_id,
        'invitation_id': invitation_row.id,
    }


def test_participant_api_activity_response_requires_bearer_challenge():
    context = _prepare_participant_api_activity_response_context('api-activity-response-auth')

    with client:
        missing = client.put(
            f"/api/v1/participant/activities/{context['activity_id']}/draft",
            json={'answer': 'draft one'},
            follow_redirects=False,
        )
        assert missing.status_code == 401
        assert missing.headers.get('www-authenticate') == 'Bearer'

        invalid = client.put(
            f"/api/v1/participant/activities/{context['activity_id']}/draft",
            json={'answer': 'draft one'},
            headers={'Authorization': 'Bearer invalid-token'},
            follow_redirects=False,
        )
        assert invalid.status_code == 401
        assert invalid.headers.get('www-authenticate') == 'Bearer'


def test_participant_api_activity_response_cookie_only_does_not_authenticate_and_html_accept_stays_json():
    context = _prepare_participant_api_activity_response_context('api-activity-response-cookie-only')

    with client:
        landing = client.get(f"/join-study?token={context['token']}", follow_redirects=False)
        assert landing.status_code == 303

        cookie_only = client.put(
            f"/api/v1/participant/activities/{context['activity_id']}/draft",
            json={'answer': 'draft cookie only'},
            follow_redirects=False,
        )
        assert cookie_only.status_code == 401
        assert cookie_only.headers.get('www-authenticate') == 'Bearer'

        html_accept = client.put(
            f"/api/v1/participant/activities/{context['activity_id']}/draft",
            json={'answer': 'draft html accept'},
            headers={'Accept': 'text/html'},
            follow_redirects=False,
        )
        assert html_accept.status_code == 401
        assert html_accept.headers.get('www-authenticate') == 'Bearer'
        assert html_accept.headers.get('content-type', '').startswith('application/json')
        assert 'csrf_session=' not in (html_accept.headers.get('set-cookie') or '')


def test_participant_api_activity_response_draft_create_and_update_return_single_row():
    from app.models import ActivityResponse

    context = _prepare_participant_api_activity_response_context('api-activity-response-draft-update')

    with client:
        created = client.put(
            f"/api/v1/participant/activities/{context['activity_id']}/draft",
            json={'answer': 'draft one', 'choices': []},
            headers={'Authorization': f"Bearer {context['api_token']}"},
            follow_redirects=False,
        )
        assert created.status_code == 200
        assert created.headers.get('cache-control') == 'no-store'
        first_body = created.json()
        assert first_body['status'] == 'draft'
        assert first_body['response_id'] > 0

        updated = client.put(
            f"/api/v1/participant/activities/{context['activity_id']}/draft",
            json={'answer': 'draft two', 'choices': ['alpha']},
            headers={'Authorization': f"Bearer {context['api_token']}"},
            follow_redirects=False,
        )
        assert updated.status_code == 200
        second_body = updated.json()
        assert second_body['status'] == 'draft'
        assert second_body['response_id'] == first_body['response_id']

    with SessionLocal() as db:
        rows = list(
            db.scalars(
                select(ActivityResponse).where(
                    ActivityResponse.activity_id == context['activity_id'],
                    ActivityResponse.participant_id == context['participant_id'],
                )
            )
        )
        assert len(rows) == 1
        assert rows[0].submitted_at is None
        assert json.loads(rows[0].value_json)['answer'] == 'draft two'


def test_participant_api_activity_response_submit_sets_final_state_and_is_idempotent_for_identical_payload():
    from app.models import ActivityResponse

    context = _prepare_participant_api_activity_response_context('api-activity-response-submit')

    with client:
        submitted = client.post(
            f"/api/v1/participant/activities/{context['activity_id']}/submit",
            json={'answer': 'final answer', 'choices': []},
            headers={'Authorization': f"Bearer {context['api_token']}"},
            follow_redirects=False,
        )
        assert submitted.status_code == 200
        submitted_body = submitted.json()
        assert submitted_body['status'] == 'submitted'
        assert submitted_body['response_id'] > 0
        assert submitted_body['submitted_at']
        assert submitted_body['updated_at']

        repeat = client.post(
            f"/api/v1/participant/activities/{context['activity_id']}/submit",
            json={'answer': 'final answer', 'choices': []},
            headers={'Authorization': f"Bearer {context['api_token']}"},
            follow_redirects=False,
        )
        assert repeat.status_code == 200
        assert repeat.json()['response_id'] == submitted_body['response_id']

        conflict = client.post(
            f"/api/v1/participant/activities/{context['activity_id']}/submit",
            json={'answer': 'different final answer', 'choices': []},
            headers={'Authorization': f"Bearer {context['api_token']}"},
            follow_redirects=False,
        )
        assert conflict.status_code == 409

        draft_after_submit = client.put(
            f"/api/v1/participant/activities/{context['activity_id']}/draft",
            json={'answer': 'attempted edit after submit'},
            headers={'Authorization': f"Bearer {context['api_token']}"},
            follow_redirects=False,
        )
        assert draft_after_submit.status_code == 409

        activities = client.get(
            '/api/v1/participant/activities',
            headers={'Authorization': f"Bearer {context['api_token']}"},
            follow_redirects=False,
        )
        assert activities.status_code == 200
        by_id = {item['activity_id']: item for item in activities.json()['data']}
        assert by_id[context['activity_id']]['response']['status'] == 'submitted'
        assert by_id[context['activity_id']]['response']['submitted_at'] is not None

        portal = client.get(
            '/api/v1/participant/portal',
            headers={'Authorization': f"Bearer {context['api_token']}"},
            follow_redirects=False,
        )
        assert portal.status_code == 200
        portal_items = {item['activity_id']: item for item in portal.json()['responses']}
        assert portal_items[context['activity_id']]['status'] == 'submitted'
        assert portal_items[context['activity_id']]['submitted_at'] is not None

    with SessionLocal() as db:
        row = db.scalar(
            select(ActivityResponse).where(
                ActivityResponse.activity_id == context['activity_id'],
                ActivityResponse.participant_id == context['participant_id'],
            )
        )
        assert row is not None
        assert row.status == 'submitted'
        assert row.submitted_at is not None


def test_participant_api_activity_response_rejects_out_of_scope_consent_withdrawn_and_missing_enrolment():
    from app.models import Activity, Participant, Study, StudyEnrolment

    context = _prepare_participant_api_activity_response_context('api-activity-response-scope')

    with SessionLocal() as db:
        scoped_activity = db.get(Activity, context['activity_id'])
        assert scoped_activity is not None
        scoped_study = db.get(Study, context['study_id'])
        assert scoped_study is not None
        second_study = Study(
            organisation_id=scoped_study.organisation_id,
            project_id=scoped_study.project_id,
            title='Out of scope study',
            code=unique_value('OUTSCOPE').upper(),
            description='Used by API scope regression tests.',
            methodology=scoped_study.methodology,
            status=scoped_study.status,
            created_by_id=scoped_study.created_by_id,
        )
        db.add(second_study)
        db.flush()
        second_activity = Activity(
            organisation_id=scoped_activity.organisation_id,
            study_id=second_study.id,
            title='Out of scope activity',
            prompt='Should return not found for this participant scope',
            activity_type='long_text',
            required=True,
            position=1,
            release_offset_days=0,
            due_offset_days=None,
        )
        db.add(second_activity)
        db.commit()
        out_of_scope_id = second_activity.id

    with client:
        wrong_scope = client.put(
            f'/api/v1/participant/activities/{out_of_scope_id}/draft',
            json={'answer': 'should not be allowed'},
            headers={'Authorization': f"Bearer {context['api_token']}"},
            follow_redirects=False,
        )
        assert wrong_scope.status_code == 404

    with SessionLocal() as db:
        participant_row = db.get(Participant, context['participant_id'])
        assert participant_row is not None
        participant_row.consent_status = 'withdrawn'
        db.commit()

    with client:
        withdrawn = client.put(
            f"/api/v1/participant/activities/{context['activity_id']}/draft",
            json={'answer': 'denied by consent'},
            headers={'Authorization': f"Bearer {context['api_token']}"},
            follow_redirects=False,
        )
        assert withdrawn.status_code == 403
        assert withdrawn.json() == {'detail': 'Participant consent is no longer active.'}

    with SessionLocal() as db:
        participant_row = db.get(Participant, context['participant_id'])
        assert participant_row is not None
        participant_row.consent_status = 'granted'
        enrolment = db.scalar(
            select(StudyEnrolment).where(
                StudyEnrolment.study_id == context['study_id'],
                StudyEnrolment.participant_id == context['participant_id'],
            )
        )
        assert enrolment is not None
        db.delete(enrolment)
        db.commit()

    with client:
        not_enrolled = client.put(
            f"/api/v1/participant/activities/{context['activity_id']}/draft",
            json={'answer': 'denied by enrolment'},
            headers={'Authorization': f"Bearer {context['api_token']}"},
            follow_redirects=False,
        )
        assert not_enrolled.status_code == 403
        assert not_enrolled.json() == {'detail': 'Participant is not enrolled in this study.'}


def test_participant_api_activity_response_rejects_invalid_payload_and_leaves_no_partial_rows():
    from app.models import ActivityResponse

    context = _prepare_participant_api_activity_response_context('api-activity-response-invalid-payload')

    with client:
        invalid = client.put(
            f"/api/v1/participant/activities/{context['activity_id']}/draft",
            json={'answer': 'draft', 'evidence_id': 0},
            headers={'Authorization': f"Bearer {context['api_token']}"},
            follow_redirects=False,
        )
        assert invalid.status_code == 422

    with SessionLocal() as db:
        row = db.scalar(
            select(ActivityResponse).where(
                ActivityResponse.activity_id == context['activity_id'],
                ActivityResponse.participant_id == context['participant_id'],
            )
        )
        assert row is None


def test_participant_api_activity_response_submit_required_activity_needs_value_and_has_no_partial_write():
    from app.models import Activity, ActivityResponse

    context = _prepare_participant_api_activity_response_context('api-activity-response-required')

    with SessionLocal() as db:
        activity_row = db.get(Activity, context['activity_id'])
        assert activity_row is not None
        activity_row.required = True
        db.commit()

    with client:
        empty_submit = client.post(
            f"/api/v1/participant/activities/{context['activity_id']}/submit",
            json={'answer': '', 'choices': []},
            headers={'Authorization': f"Bearer {context['api_token']}"},
            follow_redirects=False,
        )
        assert empty_submit.status_code == 400
        assert empty_submit.json() == {'detail': 'A response is required.'}

    with SessionLocal() as db:
        row = db.scalar(
            select(ActivityResponse).where(
                ActivityResponse.activity_id == context['activity_id'],
                ActivityResponse.participant_id == context['participant_id'],
            )
        )
        assert row is None


def test_participant_api_activity_response_submit_required_activity_rejects_blank_choices_only():
    from app.models import Activity, ActivityResponse

    context = _prepare_participant_api_activity_response_context('api-activity-response-required-blank-choices')

    with SessionLocal() as db:
        activity_row = db.get(Activity, context['activity_id'])
        assert activity_row is not None
        activity_row.required = True
        db.commit()

    with client:
        blank_choice_submit = client.post(
            f"/api/v1/participant/activities/{context['activity_id']}/submit",
            json={'answer': '', 'choices': ['   ', '']},
            headers={'Authorization': f"Bearer {context['api_token']}"},
            follow_redirects=False,
        )
        assert blank_choice_submit.status_code == 400
        assert blank_choice_submit.json() == {'detail': 'A response is required.'}

    with SessionLocal() as db:
        row = db.scalar(
            select(ActivityResponse).where(
                ActivityResponse.activity_id == context['activity_id'],
                ActivityResponse.participant_id == context['participant_id'],
            )
        )
        assert row is None


def test_participant_api_activity_response_rejects_unsupported_content_type():
    context = _prepare_participant_api_activity_response_context('api-activity-response-content-type')

    with client:
        response = client.put(
            f"/api/v1/participant/activities/{context['activity_id']}/draft",
            data='answer=text-body',
            headers={
                'Authorization': f"Bearer {context['api_token']}",
                'Content-Type': 'text/plain',
            },
            follow_redirects=False,
        )
        assert response.status_code == 415


def test_participant_api_activity_response_idempotency_key_header_bounds_are_enforced():
    context = _prepare_participant_api_activity_response_context('api-activity-response-idempotency-header')

    with client:
        too_short = client.put(
            f"/api/v1/participant/activities/{context['activity_id']}/draft",
            json={'answer': 'draft with short key'},
            headers={
                'Authorization': f"Bearer {context['api_token']}",
                'Idempotency-Key': 'short7!',
            },
            follow_redirects=False,
        )
        assert too_short.status_code == 422

        too_long = client.put(
            f"/api/v1/participant/activities/{context['activity_id']}/draft",
            json={'answer': 'draft with long key'},
            headers={
                'Authorization': f"Bearer {context['api_token']}",
                'Idempotency-Key': 'x' * 129,
            },
            follow_redirects=False,
        )
        assert too_long.status_code == 422


def test_participant_api_activity_response_integrity_race_maps_to_conflict(monkeypatch):
    from sqlalchemy.exc import IntegrityError
    import app.main as main_module

    context = _prepare_participant_api_activity_response_context('api-activity-response-integrity-race')

    def _raise_integrity_error(*_args, **_kwargs):
        raise IntegrityError('insert', {}, Exception('unique conflict'))

    monkeypatch.setattr(main_module, 'resolve_or_create_activity_response', _raise_integrity_error)

    with client:
        draft_conflict = client.put(
            f"/api/v1/participant/activities/{context['activity_id']}/draft",
            json={'answer': 'draft attempt'},
            headers={'Authorization': f"Bearer {context['api_token']}"},
            follow_redirects=False,
        )
        assert draft_conflict.status_code == 409
        assert draft_conflict.json() == {'detail': 'Activity response state conflict.'}

        submit_conflict = client.post(
            f"/api/v1/participant/activities/{context['activity_id']}/submit",
            json={'answer': 'submit attempt'},
            headers={'Authorization': f"Bearer {context['api_token']}"},
            follow_redirects=False,
        )
        assert submit_conflict.status_code == 409
        assert submit_conflict.json() == {'detail': 'Activity response state conflict.'}


def test_participant_api_activity_response_status_transition_race_maps_to_conflict(monkeypatch):
    import app.main as main_module

    context = _prepare_participant_api_activity_response_context('api-activity-response-status-race')

    with client:
        created = client.put(
            f"/api/v1/participant/activities/{context['activity_id']}/draft",
            json={'answer': 'initial draft'},
            headers={'Authorization': f"Bearer {context['api_token']}"},
            follow_redirects=False,
        )
        assert created.status_code == 200

    monkeypatch.setattr(main_module, '_update_activity_response_if_not_submitted', lambda *_args, **_kwargs: False)

    with client:
        draft_conflict = client.put(
            f"/api/v1/participant/activities/{context['activity_id']}/draft",
            json={'answer': 'draft lost race'},
            headers={'Authorization': f"Bearer {context['api_token']}"},
            follow_redirects=False,
        )
        assert draft_conflict.status_code == 409
        assert draft_conflict.json() == {'detail': 'Activity response has already been submitted.'}

        submit_conflict = client.post(
            f"/api/v1/participant/activities/{context['activity_id']}/submit",
            json={'answer': 'submit lost race'},
            headers={'Authorization': f"Bearer {context['api_token']}"},
            follow_redirects=False,
        )
        assert submit_conflict.status_code == 409
        assert submit_conflict.json() == {'detail': 'Activity response has already been submitted.'}


def test_participant_api_activity_response_invalid_evidence_reference_does_not_mutate_existing_draft():
    from app.models import ActivityResponse

    context = _prepare_participant_api_activity_response_context('api-activity-response-evidence-rollback')

    with client:
        first = client.put(
            f"/api/v1/participant/activities/{context['activity_id']}/draft",
            json={'answer': 'stable draft', 'choices': ['alpha']},
            headers={'Authorization': f"Bearer {context['api_token']}"},
            follow_redirects=False,
        )
        assert first.status_code == 200

        invalid_evidence = client.put(
            f"/api/v1/participant/activities/{context['activity_id']}/draft",
            json={'answer': 'mutating draft', 'choices': ['beta'], 'evidence_id': 999999},
            headers={'Authorization': f"Bearer {context['api_token']}"},
            follow_redirects=False,
        )
        assert invalid_evidence.status_code == 400

    with SessionLocal() as db:
        row = db.scalar(
            select(ActivityResponse).where(
                ActivityResponse.activity_id == context['activity_id'],
                ActivityResponse.participant_id == context['participant_id'],
            )
        )
        assert row is not None
        payload = json.loads(row.value_json or '{}')
        assert payload['answer'] == 'stable draft'
        assert payload['choices'] == ['alpha']
        assert row.status == 'draft'


def test_participant_api_evidence_upload_and_status_support_activity_response_reference():
    from io import BytesIO

    from app.models import EvidenceFile

    context = _prepare_participant_api_activity_response_context('api-evidence-upload-foundation')

    with client:
        upload = client.post(
            f"/api/v1/participant/activities/{context['activity_id']}/evidence-uploads",
            data={'activity_id': str(context['activity_id'])},
            files={'file': ('evidence.txt', BytesIO(b'ordinary evidence'), 'text/plain')},
            headers={
                'Authorization': f"Bearer {context['api_token']}",
                'Idempotency-Key': 'evidence-upload-stable-key',
            },
            follow_redirects=False,
        )
        assert upload.status_code == 201
        assert upload.headers.get('cache-control') == 'no-store'
        upload_body = upload.json()
        assert upload_body['evidence']['activity_id'] == context['activity_id']
        assert upload_body['evidence']['original_name'] == 'evidence.txt'
        assert upload_body['evidence']['content_type'] == 'text/plain'
        assert upload_body['evidence']['size_bytes'] == len(b'ordinary evidence')
        assert upload_body['evidence']['scan_status'] in {'pending', 'clean', 'infected', 'scan_failed'}
        evidence_id = upload_body['evidence']['evidence_id']
        replay = client.post(
            f"/api/v1/participant/activities/{context['activity_id']}/evidence-uploads",
            data={'activity_id': str(context['activity_id'])},
            files={'file': ('evidence.txt', BytesIO(b'ordinary evidence'), 'text/plain')},
            headers={
                'Authorization': f"Bearer {context['api_token']}",
                'Idempotency-Key': 'evidence-upload-stable-key',
            },
            follow_redirects=False,
        )
        assert replay.status_code == 201
        assert replay.json()['evidence']['evidence_id'] == evidence_id

    with SessionLocal() as db:
        evidence_row = db.get(EvidenceFile, evidence_id)
        assert evidence_row is not None
        assert evidence_row.response_id is not None
        assert db.scalar(
            select(func.count(EvidenceFile.id)).where(
                EvidenceFile.participant_id == context['participant_id'],
                EvidenceFile.activity_id == context['activity_id'],
            )
        ) == 1
        evidence_row.scan_detail = 'Internal scanner diagnostic must not reach a participant.'
        db.commit()

    with client:
        status = client.get(
            f"/api/v1/participant/evidence/{evidence_id}/status",
            headers={'Authorization': f"Bearer {context['api_token']}"},
            follow_redirects=False,
        )
        assert status.status_code == 200
        assert status.headers.get('cache-control') == 'no-store'
        status_body = status.json()
        assert status_body['evidence']['evidence_id'] == evidence_id
        assert 'scan_detail' not in status_body['evidence']
        assert 'Internal scanner diagnostic' not in status.text
        assert status_body['downloadable'] == (status_body['evidence']['scan_status'] == 'clean')

        drafted = client.put(
            f"/api/v1/participant/activities/{context['activity_id']}/draft",
            json={'answer': 'with evidence', 'choices': [], 'evidence_id': evidence_id},
            headers={'Authorization': f"Bearer {context['api_token']}"},
            follow_redirects=False,
        )
        assert drafted.status_code == 200

        detail = client.get(
            f"/api/v1/participant/activities/{context['activity_id']}",
            headers={'Authorization': f"Bearer {context['api_token']}"},
            follow_redirects=False,
        )
        assert detail.status_code == 200
        assert detail.json()['response']['value']['evidence_id'] == evidence_id


@pytest.mark.parametrize(
    ("activity_type", "filename", "content_type", "payload"),
    [
        ("photo", "field-photo.jpg", "image/jpeg", b"synthetic-photo"),
        ("audio", "voice-diary.m4a", "audio/mp4", b"synthetic-audio"),
    ],
)
def test_participant_api_media_activity_upload_completes_response(
    activity_type,
    filename,
    content_type,
    payload,
    monkeypatch,
):
    from io import BytesIO

    import app.main as main_module
    from app.models import Activity, ActivityResponse, EvidenceFile

    context = _prepare_participant_api_activity_response_context(
        f"api-{activity_type}-completion"
    )
    with SessionLocal() as db:
        activity_row = db.get(Activity, context["activity_id"])
        assert activity_row is not None
        activity_row.activity_type = activity_type
        db.commit()
    monkeypatch.setattr(main_module, "scan_file", lambda _path: ("clean", "Clean"))

    with client:
        upload = client.post(
            f"/api/v1/participant/activities/{context['activity_id']}/evidence-uploads",
            data={"activity_id": str(context["activity_id"])},
            files={"file": (filename, BytesIO(payload), content_type)},
            headers={
                "Authorization": f"Bearer {context['api_token']}",
                "Idempotency-Key": f"{activity_type}-completion-key",
            },
            follow_redirects=False,
        )
        assert upload.status_code == 201
        evidence_id = upload.json()["evidence"]["evidence_id"]

        history = client.get(
            "/api/v1/participant/submissions",
            headers={"Authorization": f"Bearer {context['api_token']}"},
        )
        assert history.status_code == 200
        history_item = history.json()["data"][0]
        assert history_item["status"] == "submitted"
        assert history_item["evidence"][0]["evidence_id"] == evidence_id

    with SessionLocal() as db:
        evidence_row = db.get(EvidenceFile, evidence_id)
        response_row = db.get(ActivityResponse, evidence_row.response_id)
        assert response_row.status == "submitted"
        assert response_row.submitted_at is not None
        assert json.loads(response_row.value_json)["evidence_id"] == evidence_id
        activity_row = db.get(Activity, context["activity_id"])
        activity_row.activity_type = "long_text"
        db.commit()

@pytest.mark.parametrize("activity_type", ["photo", "audio"])
def test_participant_api_media_activity_cannot_be_finalised_before_evidence_upload(
    activity_type, monkeypatch
):
    from io import BytesIO

    import app.main as main_module
    from app.models import Activity, ActivityResponse, EvidenceFile

    context = _prepare_participant_api_activity_response_context(
        f"api-{activity_type}-requires-evidence"
    )
    with SessionLocal() as db:
        activity_row = db.get(Activity, context["activity_id"])
        assert activity_row is not None
        activity_row.activity_type = activity_type
        db.commit()

    with client:
        premature_submit = client.post(
            f"/api/v1/participant/activities/{context['activity_id']}/submit",
            json={"answer": "", "choices": []},
            headers={"Authorization": f"Bearer {context['api_token']}"},
            follow_redirects=False,
        )
        assert premature_submit.status_code == 400
        assert premature_submit.json() == {
            "detail": "Upload the required evidence before submitting this activity."
        }

    with SessionLocal() as db:
        assert db.scalar(
            select(ActivityResponse).where(
                ActivityResponse.activity_id == context["activity_id"],
                ActivityResponse.participant_id == context["participant_id"],
            )
        ) is None

    monkeypatch.setattr(main_module, "scan_file", lambda _path: ("clean", "Clean"))
    filename = "field-photo.jpg" if activity_type == "photo" else "voice-diary.m4a"
    content_type = "image/jpeg" if activity_type == "photo" else "audio/mp4"
    with client:
        uploaded = client.post(
            f"/api/v1/participant/activities/{context['activity_id']}/evidence-uploads",
            data={"activity_id": str(context["activity_id"])},
            files={"file": (filename, BytesIO(b"media"), content_type)},
            headers={
                "Authorization": f"Bearer {context['api_token']}",
                "Idempotency-Key": f"{activity_type}-requires-evidence-key",
            },
            follow_redirects=False,
        )
        assert uploaded.status_code == 201
        evidence_id = uploaded.json()["evidence"]["evidence_id"]

    with SessionLocal() as db:
        evidence_row = db.get(EvidenceFile, evidence_id)
        assert evidence_row is not None
        response_row = db.get(ActivityResponse, evidence_row.response_id)
        assert response_row is not None
        assert response_row.status == "submitted"
        assert json.loads(response_row.value_json)["evidence_id"] == evidence_id
        activity_row = db.get(Activity, context["activity_id"])
        assert activity_row is not None
        activity_row.activity_type = "long_text"
        db.commit()


def test_participant_api_evidence_upload_rejects_mismatched_form_activity_id():
    from io import BytesIO

    context = _prepare_participant_api_activity_response_context('api-evidence-upload-form-mismatch')

    with client:
        mismatch = client.post(
            f"/api/v1/participant/activities/{context['activity_id']}/evidence-uploads",
            data={'activity_id': str(context['activity_id'] + 1)},
            files={'file': ('mismatch.txt', BytesIO(b'ordinary evidence'), 'text/plain')},
            headers={'Authorization': f"Bearer {context['api_token']}"},
            follow_redirects=False,
        )
        assert mismatch.status_code == 400
        assert mismatch.json() == {'detail': 'Form activity_id does not match path activity_id.'}


def test_participant_api_evidence_status_is_scoped_to_participant_context():
    from io import BytesIO

    first = _prepare_participant_api_activity_response_context('api-evidence-status-scope-a')
    second = _prepare_participant_api_activity_response_context('api-evidence-status-scope-b')

    with client:
        upload = client.post(
            f"/api/v1/participant/activities/{first['activity_id']}/evidence-uploads",
            data={'activity_id': str(first['activity_id'])},
            files={'file': ('scope.txt', BytesIO(b'ordinary evidence'), 'text/plain')},
            headers={'Authorization': f"Bearer {first['api_token']}"},
            follow_redirects=False,
        )
        assert upload.status_code == 201
        evidence_id = upload.json()['evidence']['evidence_id']

        blocked = client.get(
            f"/api/v1/participant/evidence/{evidence_id}/status",
            headers={'Authorization': f"Bearer {second['api_token']}"},
            follow_redirects=False,
        )
        assert blocked.status_code == 404


def test_participant_api_access_matrix_is_invitation_scoped_and_denies_customer_routes():
    """A participant bearer can only read its own active invitation scope."""
    from app.models import (
        Activity,
        Organisation,
        ParticipantMessage,
        Project,
        Study,
        User,
    )

    first = _prepare_participant_api_activity_response_context('api-access-matrix-a')
    second = _prepare_participant_api_activity_response_context('api-access-matrix-b')

    with SessionLocal() as db:
        first_study = db.get(Study, first['study_id'])
        assert first_study is not None
        first_activity = db.get(Activity, first['activity_id'])
        assert first_activity is not None
        owner = db.scalar(
            select(User).where(User.organisation_id == first_study.organisation_id).order_by(User.id.asc())
        )
        assert owner is not None

        same_org_other_study = Study(
            organisation_id=first_study.organisation_id,
            project_id=first_study.project_id,
            title='Other study outside participant scope',
            code=unique_value('ACCESS-OOS').upper(),
            description='Must not be visible to this invitation.',
            methodology=first_study.methodology,
            status=first_study.status,
            created_by_id=owner.id,
        )
        db.add(same_org_other_study)
        db.flush()
        other_study_activity = Activity(
            organisation_id=first_study.organisation_id,
            study_id=same_org_other_study.id,
            title='Other study activity',
            prompt='Must not be visible.',
            activity_type='long_text',
            required=True,
            position=1,
            release_offset_days=0,
            due_offset_days=None,
        )
        other_org = Organisation(name=unique_value('Access tenant'), slug=unique_value('access-tenant').lower())
        db.add(other_study_activity)
        db.add(other_org)
        db.flush()
        external_project = Project(
            organisation_id=other_org.id,
            title='Other tenant project',
            code=unique_value('ACCESS-PROJECT').upper(),
            description='Must not be visible.',
            status='active',
            created_by_id=owner.id,
        )
        db.add(external_project)
        db.flush()
        external_study = Study(
            organisation_id=other_org.id,
            project_id=external_project.id,
            title='Other tenant study',
            code=unique_value('ACCESS-STUDY').upper(),
            description='Must not be visible.',
            methodology='diary',
            status='active',
            created_by_id=owner.id,
        )
        db.add(external_study)
        db.flush()
        external_activity = Activity(
            organisation_id=other_org.id,
            study_id=external_study.id,
            title='Other tenant activity',
            prompt='Must not be visible.',
            activity_type='long_text',
            required=True,
            position=1,
            release_offset_days=0,
            due_offset_days=None,
        )
        db.add(external_activity)
        db.add(ParticipantMessage(
            organisation_id=first_study.organisation_id,
            study_id=first['study_id'],
            participant_id=second['participant_id'],
            sender_type='researcher',
            body='Only participant B may read this message.',
            internal_note=False,
        ))
        db.commit()
        other_study_id = same_org_other_study.id
        other_study_activity_id = other_study_activity.id
        external_activity_id = external_activity.id

    headers = {'Authorization': f"Bearer {first['api_token']}"}
    with client:
        client.cookies.clear()
        activities = client.get('/api/v1/participant/activities', headers=headers, follow_redirects=False)
        assert activities.status_code == 200
        visible_activity_ids = {item['activity_id'] for item in activities.json()['data']}
        assert first['activity_id'] in visible_activity_ids
        assert other_study_activity_id not in visible_activity_ids
        assert external_activity_id not in visible_activity_ids

        same_study_peer_message = client.get('/api/v1/participant/messages', headers=headers, follow_redirects=False)
        assert same_study_peer_message.status_code == 200
        assert 'Only participant B may read this message.' not in same_study_peer_message.text

        requested_other_study = client.get(
            f'/api/v1/participant/activities?study_id={other_study_id}', headers=headers, follow_redirects=False,
        )
        assert requested_other_study.status_code == 403
        assert client.get(
            f'/api/v1/participant/activities/{other_study_activity_id}', headers=headers, follow_redirects=False,
        ).status_code == 404
        assert client.get(
            f'/api/v1/participant/activities/{external_activity_id}', headers=headers, follow_redirects=False,
        ).status_code == 404

        # A bearer token cannot be used as a researcher/customer session.
        customer_route = client.get('/participants', headers=headers, follow_redirects=False)
        assert customer_route.status_code == 303
        assert customer_route.headers['location'] == '/login'
        assert client.get('/admin', headers=headers, follow_redirects=False).status_code == 303


def test_participant_api_evidence_upload_rejects_after_response_submission():
    from io import BytesIO

    context = _prepare_participant_api_activity_response_context('api-evidence-upload-after-submit')

    with client:
        submitted = client.post(
            f"/api/v1/participant/activities/{context['activity_id']}/submit",
            json={'answer': 'finalised response', 'choices': []},
            headers={'Authorization': f"Bearer {context['api_token']}"},
            follow_redirects=False,
        )
        assert submitted.status_code == 200

        upload = client.post(
            f"/api/v1/participant/activities/{context['activity_id']}/evidence-uploads",
            data={'activity_id': str(context['activity_id'])},
            files={'file': ('late.txt', BytesIO(b'ordinary evidence'), 'text/plain')},
            headers={'Authorization': f"Bearer {context['api_token']}"},
            follow_redirects=False,
        )
        assert upload.status_code == 409
        assert upload.json() == {'detail': 'Activity response has already been submitted.'}


def test_participant_api_messages_list_and_create_excludes_internal_notes():
    from app.models import Participant, ParticipantMessage

    context = _prepare_participant_api_activity_response_context('api-messages-list-create')

    with SessionLocal() as db:
        participant_row = db.get(Participant, context['participant_id'])
        assert participant_row is not None
        internal = ParticipantMessage(
            organisation_id=participant_row.organisation_id,
            study_id=context['study_id'],
            participant_id=context['participant_id'],
            sender_type='researcher',
            sender_user_id=None,
            body='internal note',
            internal_note=True,
        )
        visible = ParticipantMessage(
            organisation_id=participant_row.organisation_id,
            study_id=context['study_id'],
            participant_id=context['participant_id'],
            sender_type='researcher',
            sender_user_id=None,
            body='visible note',
            internal_note=False,
        )
        db.add(internal)
        db.add(visible)
        db.commit()

    with client:
        listed = client.get(
            '/api/v1/participant/messages',
            headers={'Authorization': f"Bearer {context['api_token']}"},
            follow_redirects=False,
        )
        assert listed.status_code == 200
        assert listed.headers.get('cache-control') == 'no-store'
        listed_bodies = [x['body'] for x in listed.json()['data']]
        assert 'visible note' in listed_bodies
        assert 'internal note' not in listed_bodies

        created = client.post(
            '/api/v1/participant/messages',
            json={'body': 'participant message from app'},
            headers={
                'Authorization': f"Bearer {context['api_token']}",
                'Idempotency-Key': 'msg-create-1234',
            },
            follow_redirects=False,
        )
        assert created.status_code == 201
        assert created.headers.get('cache-control') == 'no-store'
        assert created.json()['message']['sender_type'] == 'participant'
        assert created.json()['message']['body'] == 'participant message from app'

        duplicate = client.post(
            '/api/v1/participant/messages',
            json={'body': 'participant message from app'},
            headers={
                'Authorization': f"Bearer {context['api_token']}",
                'Idempotency-Key': 'msg-create-1234',
            },
            follow_redirects=False,
        )
        assert duplicate.status_code == 201
        assert duplicate.json()['message']['message_id'] == created.json()['message']['message_id']

        mismatched_duplicate = client.post(
            '/api/v1/participant/messages',
            json={'body': 'different message using the same key'},
            headers={
                'Authorization': f"Bearer {context['api_token']}",
                'Idempotency-Key': 'msg-create-1234',
            },
            follow_redirects=False,
        )
        assert mismatched_duplicate.status_code == 409


def test_participant_api_privacy_withdrawal_request_withdraws_requested_study_only():
    from app.models import Participant, ParticipantInvitation, ParticipantPrivacyRequest, PublicAuthSession, StudyEnrolment

    context = _prepare_participant_api_activity_response_context('api-privacy-withdrawal')

    with client:
        response = client.post(
            '/api/v1/participant/privacy/withdrawal-requests',
            json={
                'scope': 'study',
                'study_id': context['study_id'],
                'confirmed': True,
            },
            headers={
                'Authorization': f"Bearer {context['api_token']}",
                'Idempotency-Key': 'withdrawal-1234',
            },
            follow_redirects=False,
        )
        assert response.status_code == 202
        body = response.json()
        assert body['request_type'] == 'withdrawal'
        assert body['status'] == 'completed'
        assert body['request_id'] >= 1

        duplicate = client.post(
            '/api/v1/participant/privacy/withdrawal-requests',
            json={'scope': 'study', 'study_id': context['study_id'], 'confirmed': True},
            headers={
                'Authorization': f"Bearer {context['api_token']}",
                'Idempotency-Key': 'withdrawal-1234',
            },
            follow_redirects=False,
        )
        assert duplicate.status_code == 401

    with SessionLocal() as db:
        participant_row = db.get(Participant, context['participant_id'])
        assert participant_row is not None
        assert participant_row.consent_status == 'granted'
        assert participant_row.status == 'active'
        enrolment = db.scalar(
            select(StudyEnrolment).where(
                StudyEnrolment.study_id == context['study_id'],
                StudyEnrolment.participant_id == context['participant_id'],
            )
        )
        assert enrolment is not None
        assert enrolment.status == 'withdrawn'
        invitation = db.scalar(select(ParticipantInvitation).where(ParticipantInvitation.id == context['invitation_id']))
        assert invitation is not None and invitation.revoked_at is not None
        assert db.scalar(select(PublicAuthSession).where(PublicAuthSession.participant_invitation_id == invitation.id, PublicAuthSession.revoked_at.is_(None))) is None
        privacy_request = db.get(ParticipantPrivacyRequest, body['request_id'])
        assert privacy_request is not None
        assert privacy_request.status == 'completed'


def test_participant_api_privacy_deletion_removes_active_study_data_and_keeps_only_minimised_lifecycle_evidence():
    from app.models import AnalysisCanvas, AnalysisCanvasNode, AnalysisTarget, AnalyticalRelationship, ActivityResponse, EvidenceFile, OutboxEmail, Participant, ParticipantAppAccessCode, ParticipantInvitation, ParticipantMessage, ParticipantPrivacyRequest, PublicAuthSession, ResearchFinding, StudyEnrolment, User
    from app.security import token_hash

    context = _prepare_participant_api_activity_response_context('api-privacy-deletion')

    with SessionLocal() as db:
        response_row = ActivityResponse(
            organisation_id=context['organisation_id'], study_id=context['study_id'],
            activity_id=context['activity_id'], participant_id=context['participant_id'],
            value_json='{"answer":"remove me"}', status='draft',
        )
        db.add(response_row); db.flush()
        db.add(ParticipantMessage(organisation_id=context['organisation_id'], study_id=context['study_id'], participant_id=context['participant_id'], sender_type='participant', body='remove me'))
        evidence_row = EvidenceFile(organisation_id=context['organisation_id'], study_id=context['study_id'], activity_id=context['activity_id'], participant_id=context['participant_id'], response_id=response_row.id, original_name='remove.txt', stored_name='delete-test.txt', content_type='text/plain')
        db.add(evidence_row)
        db.flush()
        author = db.scalar(select(User).where(User.organisation_id == context['organisation_id']).order_by(User.id))
        assert author is not None
        response_target = AnalysisTarget(organisation_id=context['organisation_id'], study_id=context['study_id'], target_type='activity_response', activity_response_id=response_row.id, anchor_json='{"start": 0, "end": 9}', created_by_id=author.id)
        db.add_all([
            response_target,
            AnalysisTarget(organisation_id=context['organisation_id'], study_id=context['study_id'], target_type='evidence_file', evidence_file_id=evidence_row.id, anchor_json='{"region": "future"}', created_by_id=author.id),
            AnalysisTarget(organisation_id=context['organisation_id'], study_id=context['study_id'], target_type='participant_case', participant_id=context['participant_id'], created_by_id=author.id),
        ])
        db.flush()
        finding = ResearchFinding(organisation_id=context['organisation_id'], study_id=context['study_id'], title='Reusable study finding', body='A study-level researcher interpretation.', created_by_id=author.id)
        db.add(finding); db.flush()
        db.add(AnalyticalRelationship(organisation_id=context['organisation_id'], study_id=context['study_id'], source_type='finding', source_id=finding.id, relationship_type='supports', target_type='analysis_target', target_id=response_target.id, rationale='Participant-derived source link', created_by_id=author.id))
        canvas = AnalysisCanvas(organisation_id=context['organisation_id'], study_id=context['study_id'], owner_id=author.id)
        db.add(canvas); db.flush()
        db.add(AnalysisCanvasNode(organisation_id=context['organisation_id'], study_id=context['study_id'], canvas_id=canvas.id, object_type='analysis_target', object_id=response_target.id, x=20, y=30, added_by_id=author.id))
        db.add(ParticipantAppAccessCode(organisation_id=context['organisation_id'], participant_invitation_id=context['invitation_id'], code_hash=token_hash('account-deletion-code'), expires_at=now() + timedelta(minutes=30)))
        # Legacy rows have no verified participant link and must not be deleted
        # by recipient matching, even where their content might be sensitive.
        db.add(OutboxEmail(organisation_id=context['organisation_id'], recipient='legacy@example.org', subject='Legacy', body='unlinked legacy email'))
        db.commit(); finding_id = finding.id

    with client:
        response = client.post(
            '/api/v1/participant/privacy/deletion-requests',
            json={
                'mode_preference': 'delete',
                'study_id': context['study_id'],
                'scope': 'account',
                'confirmed': True,
            },
            headers={
                'Authorization': f"Bearer {context['api_token']}",
                'Idempotency-Key': 'deletion-1234',
            },
            follow_redirects=False,
        )
        assert response.status_code == 202
        body = response.json()
        assert body['request_type'] == 'deletion'
        assert body['status'] == 'completed'
        assert body['request_id'] >= 1

        duplicate = client.post(
            '/api/v1/participant/privacy/deletion-requests',
            json={'mode_preference': 'delete', 'confirmed': True},
            headers={
                'Authorization': f"Bearer {context['api_token']}",
                'Idempotency-Key': 'deletion-1234',
            },
            follow_redirects=False,
        )
        assert duplicate.status_code == 401

    with SessionLocal() as db:
        from app.models import AnalyticalRelationship, ResearchFinding
        assert db.get(Participant, context['participant_id']) is None
        assert db.scalar(select(ActivityResponse).where(ActivityResponse.participant_id == context['participant_id'])) is None
        assert db.scalar(select(EvidenceFile).where(EvidenceFile.participant_id == context['participant_id'])) is None
        assert db.scalar(select(AnalysisTarget).where(AnalysisTarget.organisation_id == context['organisation_id'], AnalysisTarget.study_id == context['study_id'])) is None
        assert db.scalar(select(AnalysisCanvasNode).where(AnalysisCanvasNode.organisation_id == context['organisation_id'], AnalysisCanvasNode.study_id == context['study_id'])) is None
        assert db.scalar(select(AnalysisCanvas).where(AnalysisCanvas.organisation_id == context['organisation_id'], AnalysisCanvas.study_id == context['study_id'])) is not None
        assert db.get(ResearchFinding, finding_id) is not None
        assert db.scalar(select(AnalyticalRelationship).where(AnalyticalRelationship.source_type == 'finding', AnalyticalRelationship.source_id == finding_id)) is None
        assert db.scalar(select(ParticipantMessage).where(ParticipantMessage.participant_id == context['participant_id'])) is None
        assert db.scalar(select(StudyEnrolment).where(StudyEnrolment.participant_id == context['participant_id'])) is None
        assert db.scalar(select(ParticipantInvitation).where(ParticipantInvitation.participant_id == context['participant_id'])) is None
        assert db.scalar(select(ParticipantAppAccessCode).where(ParticipantAppAccessCode.participant_invitation_id == context['invitation_id'])) is None
        assert db.scalar(select(PublicAuthSession).where(PublicAuthSession.participant_invitation_id == context['invitation_id'])) is None
        assert db.scalar(select(OutboxEmail).where(OutboxEmail.participant_id == context['participant_id'])) is None
        assert db.scalar(select(OutboxEmail).where(OutboxEmail.recipient == 'legacy@example.org')) is not None
        request_row = db.get(ParticipantPrivacyRequest, body['request_id'])
        assert request_row is not None
        assert request_row.status == 'completed'
        assert request_row.participant_id is None


def test_participant_api_account_deletion_clears_historical_privacy_request_identity_links():
    """A prior study request must not block a later account deletion.

    The retained lifecycle records are deliberately minimised: they remain as
    accountability evidence, but no longer point to the deleted participant.
    This also exercises the PostgreSQL foreign-key path which cannot be
    represented by a dangling historical privacy request.
    """
    from app.models import (
        ActivityResponse,
        EvidenceFile,
        Participant,
        ParticipantAppAccessCode,
        ParticipantInvitation,
        ParticipantMessage,
        ParticipantPrivacyRequest,
        PublicAuthSession,
        StudyEnrolment,
    )
    from app.security import token_hash

    context = _prepare_participant_api_activity_response_context('api-privacy-history-link')
    unaffected = _prepare_participant_api_activity_response_context('api-privacy-history-unaffected')

    # This is the same submitted-response route the released mobile client
    # uses; the participant has consented in the context helper above.
    with client:
        submitted = client.post(
            f"/api/v1/participant/activities/{context['activity_id']}/submit",
            json={'answer': 'Synthetic submitted response', 'choices': []},
            headers={'Authorization': f"Bearer {context['api_token']}"},
            follow_redirects=False,
        )
        assert submitted.status_code == 200
        response_id = submitted.json()['response_id']

    with SessionLocal() as db:
        historical = ParticipantPrivacyRequest(
            organisation_id=context['organisation_id'],
            participant_id=context['participant_id'],
            study_id=context['study_id'],
            request_type='withdrawal',
            scope='study',
            status='completed',
            categories_json='["study_access"]',
            completed_at=now(),
        )
        db.add(historical)
        db.add(
            ParticipantMessage(
                organisation_id=context['organisation_id'],
                study_id=context['study_id'],
                participant_id=context['participant_id'],
                sender_type='participant',
                body='Synthetic participant message',
            )
        )
        db.add(
            EvidenceFile(
                organisation_id=context['organisation_id'],
                study_id=context['study_id'],
                activity_id=context['activity_id'],
                participant_id=context['participant_id'],
                response_id=response_id,
                original_name='synthetic-evidence.txt',
                stored_name='synthetic-history-link-evidence.txt',
                content_type='text/plain',
            )
        )
        db.add(
            ParticipantAppAccessCode(
                organisation_id=context['organisation_id'],
                participant_invitation_id=context['invitation_id'],
                code_hash=token_hash('synthetic-history-link-code'),
                expires_at=now() + timedelta(minutes=30),
            )
        )
        db.commit()
        historical_id = historical.id

    with client:
        response = client.post(
            '/api/v1/participant/privacy/deletion-requests',
            json={'mode_preference': 'delete', 'scope': 'account', 'confirmed': True},
            headers={
                'Authorization': f"Bearer {context['api_token']}",
                'Idempotency-Key': 'deletion-history-link-1234',
            },
            follow_redirects=False,
        )
        assert response.status_code == 202
        assert response.json()['status'] == 'completed'
        revoked_session = client.get(
            '/api/v1/participant/activities',
            headers={'Authorization': f"Bearer {context['api_token']}"},
            follow_redirects=False,
        )
        assert revoked_session.status_code == 401

    with SessionLocal() as db:
        assert db.get(Participant, context['participant_id']) is None
        assert db.get(Participant, unaffected['participant_id']) is not None
        assert db.scalar(select(ActivityResponse).where(ActivityResponse.participant_id == context['participant_id'])) is None
        assert db.scalar(select(EvidenceFile).where(EvidenceFile.participant_id == context['participant_id'])) is None
        assert db.scalar(select(ParticipantMessage).where(ParticipantMessage.participant_id == context['participant_id'])) is None
        assert db.scalar(select(StudyEnrolment).where(StudyEnrolment.participant_id == context['participant_id'])) is None
        assert db.scalar(select(ParticipantInvitation).where(ParticipantInvitation.participant_id == context['participant_id'])) is None
        assert db.scalar(select(ParticipantAppAccessCode).where(ParticipantAppAccessCode.participant_invitation_id == context['invitation_id'])) is None
        assert db.scalar(select(PublicAuthSession).where(PublicAuthSession.participant_invitation_id == context['invitation_id'])) is None
        historical = db.get(ParticipantPrivacyRequest, historical_id)
        current = db.get(ParticipantPrivacyRequest, response.json()['request_id'])
        assert historical is not None and historical.participant_id is None
        assert current is not None and current.participant_id is None
        assert historical.status == 'completed'
        assert current.status == 'completed'


def test_participant_api_account_deletion_rejects_cross_tenant_study_without_revoking_access():
    from app.models import Organisation, Participant, ParticipantInvitation, Project, Study, StudyEnrolment, User

    context = _prepare_participant_api_activity_response_context('api-privacy-cross-tenant')

    with SessionLocal() as db:
        current_study = db.get(Study, context['study_id'])
        assert current_study is not None
        owner = db.scalar(
            select(User).where(User.organisation_id == current_study.organisation_id).order_by(User.id.asc())
        )
        assert owner is not None
        other_org = Organisation(
            name=unique_value('Deletion isolation tenant'),
            slug=unique_value('deletion-isolation').lower(),
        )
        db.add(other_org)
        db.flush()
        other_project = Project(
            organisation_id=other_org.id,
            title='Other tenant project',
            code=unique_value('DELETE-ISOLATION-PROJECT').upper(),
            description='Must remain outside participant scope.',
            status='active',
            created_by_id=owner.id,
        )
        db.add(other_project)
        db.flush()
        other_study = Study(
            organisation_id=other_org.id,
            project_id=other_project.id,
            title='Other tenant study',
            code=unique_value('DELETE-ISOLATION-STUDY').upper(),
            description='Must remain outside participant scope.',
            methodology='diary',
            status='recruiting',
            created_by_id=owner.id,
        )
        db.add(other_study)
        db.commit()
        other_study_id = other_study.id

    with client:
        response = client.post(
            '/api/v1/participant/privacy/deletion-requests',
            json={
                'mode_preference': 'delete',
                'study_id': other_study_id,
                'scope': 'account',
                'confirmed': True,
            },
            headers={
                'Authorization': f"Bearer {context['api_token']}",
                'Idempotency-Key': 'deletion-cross-tenant-1234',
            },
            follow_redirects=False,
        )
        assert response.status_code == 403

    with SessionLocal() as db:
        participant_row = db.get(Participant, context['participant_id'])
        assert participant_row is not None
        invitation = db.get(ParticipantInvitation, context['invitation_id'])
        assert invitation is not None and invitation.revoked_at is None
        enrolment = db.scalar(
            select(StudyEnrolment).where(
                StudyEnrolment.organisation_id == context['organisation_id'],
                StudyEnrolment.study_id == context['study_id'],
                StudyEnrolment.participant_id == context['participant_id'],
            )
        )
        assert enrolment is not None and enrolment.status != 'withdrawn'


def test_participant_api_privacy_deletion_storage_failure_is_retryable_and_does_not_delete_other_participants(monkeypatch):
    from app.models import ActivityResponse, EvidenceFile, Participant, ParticipantPrivacyRequest
    import app.main as main_module

    first = _prepare_participant_api_activity_response_context('api-privacy-delete-failure-a')
    second = _prepare_participant_api_activity_response_context('api-privacy-delete-failure-b')
    with SessionLocal() as db:
        response_row = ActivityResponse(organisation_id=first['organisation_id'], study_id=first['study_id'], activity_id=first['activity_id'], participant_id=first['participant_id'], value_json='{}')
        db.add(response_row); db.flush()
        db.add(EvidenceFile(organisation_id=first['organisation_id'], study_id=first['study_id'], activity_id=first['activity_id'], participant_id=first['participant_id'], response_id=response_row.id, original_name='retry.txt', stored_name='retry-test.txt', content_type='text/plain'))
        db.commit()

    def unavailable(_key):
        raise RuntimeError('storage temporarily unavailable')

    monkeypatch.setattr(main_module.storage, 'delete', unavailable)
    with client:
        response = client.post(
            '/api/v1/participant/privacy/deletion-requests',
            json={'mode_preference': 'delete', 'scope': 'account', 'confirmed': True},
            headers={'Authorization': f"Bearer {first['api_token']}", 'Idempotency-Key': 'deletion-retry-1234'},
            follow_redirects=False,
        )
        assert response.status_code == 202
        assert response.json()['status'] == 'failed_retrying'

    with SessionLocal() as db:
        assert db.get(Participant, first['participant_id']) is not None
        assert db.get(Participant, second['participant_id']) is not None
        request_row = db.get(ParticipantPrivacyRequest, response.json()['request_id'])
        assert request_row is not None
        assert request_row.status == 'failed_retrying'
        assert request_row.retriable is True
        assert request_row.retry_count == 1


def test_participant_api_deletion_retains_minimised_request_when_controller_documents_exception():
    from app.models import Participant, ParticipantPrivacyRequest, StudyGovernance

    context = _prepare_participant_api_activity_response_context('api-privacy-controller-exception')
    with SessionLocal() as db:
        governance = db.scalar(select(StudyGovernance).where(StudyGovernance.study_id == context['study_id']))
        if governance is None:
            governance = StudyGovernance(
                organisation_id=context['organisation_id'],
                study_id=context['study_id'],
            )
            db.add(governance)
        governance.deletion_retention_exception = 'Statutory retention exception recorded by the controller.'
        db.commit()

    with client:
        response = client.post(
            '/api/v1/participant/privacy/deletion-requests',
            json={'mode_preference': 'delete', 'scope': 'account', 'confirmed': True},
            headers={'Authorization': f"Bearer {context['api_token']}", 'Idempotency-Key': 'deletion-exception-1234'},
            follow_redirects=False,
        )
        assert response.status_code == 202
        assert response.json()['status'] == 'requires_controller_review'

    with SessionLocal() as db:
        assert db.get(Participant, context['participant_id']) is not None
        request_row = db.get(ParticipantPrivacyRequest, response.json()['request_id'])
        assert request_row is not None
        assert request_row.status == 'requires_controller_review'
        assert request_row.retriable is False
        assert 'controller_documented_retention_exception' in request_row.retention_exceptions_json


def test_participant_privacy_api_rejects_unnecessary_reason_text_and_unsupported_anonymisation_choice():
    context = _prepare_participant_api_activity_response_context('api-privacy-minimisation')
    with client:
        withdrawal = client.post(
            '/api/v1/participant/privacy/withdrawal-requests',
            json={'confirmed': True, 'reason': 'Do not retain this text.'},
            headers={'Authorization': f"Bearer {context['api_token']}", 'Idempotency-Key': 'withdrawal-minimise-1234'},
        )
        assert withdrawal.status_code == 422
        deletion = client.post(
            '/api/v1/participant/privacy/deletion-requests',
            json={'confirmed': True, 'mode_preference': 'anonymise'},
            headers={'Authorization': f"Bearer {context['api_token']}", 'Idempotency-Key': 'delete-minimise-1234'},
        )
        assert deletion.status_code == 422


def test_outbox_retention_is_explicit_and_does_not_rely_on_recipient_matching():
    from datetime import timedelta
    from app.models import OutboxEmail
    from app.services import purge_expired_outbox

    context = _prepare_participant_api_activity_response_context('outbox-retention')
    with SessionLocal() as db:
        linked = db.scalar(select(OutboxEmail).where(OutboxEmail.participant_id == context['participant_id']))
        assert linked is not None
        assert linked.study_id == context['study_id']
        assert linked.retention_expires_at > linked.created_at
        expired = OutboxEmail(
            organisation_id=context['organisation_id'],
            recipient='expired@example.org',
            subject='Expired',
            body='No participant link needed for expiry.',
            retention_expires_at=now() - timedelta(seconds=1),
        )
        db.add(expired)
        db.flush()
        expired_id = expired.id
        assert purge_expired_outbox(db) >= 1
        db.commit()
        assert db.get(OutboxEmail, expired_id) is None


def test_project_research_workspace_shows_full_source_entries_and_scopes_access():
    """The workspace remains project/organisation scoped while exposing source text."""
    from app.models import (
        Activity,
        ActivityResponse,
        AnalysisTarget,
        CodeApplication,
        EvidenceFile,
        Organisation,
        Participant,
        Project,
        ResearchCode,
        Study,
        StudyEnrolment,
    )
    from app.passage_coding import text_anchor

    suffix = unique_value("workspace")
    with SessionLocal() as db:
        administrator = db.scalar(select(User).where(User.email == "admin@politis.local"))
        project = Project(
            organisation_id=administrator.organisation_id,
            title=f"Workspace {suffix}",
            code=suffix.upper(),
            created_by_id=administrator.id,
        )
        db.add(project)
        db.flush()
        study = Study(
            organisation_id=administrator.organisation_id,
            project_id=project.id,
            title="Longitudinal diary",
            code=f"S{suffix.upper()}",
            created_by_id=administrator.id,
        )
        participant = Participant(
            organisation_id=administrator.organisation_id,
            reference=f"P-{suffix}".upper(),
            name="Dossier participant",
            created_by_id=administrator.id,
        )
        db.add_all([study, participant])
        db.flush()
        db.add(StudyEnrolment(
            organisation_id=administrator.organisation_id,
            study_id=study.id,
            participant_id=participant.id,
        ))
        activity = Activity(
            organisation_id=administrator.organisation_id,
            study_id=study.id,
            title="Week one",
            prompt="What changed this week?",
        )
        db.add(activity)
        db.flush()
        response = ActivityResponse(
            organisation_id=administrator.organisation_id,
            study_id=study.id,
            activity_id=activity.id,
            participant_id=participant.id,
            status="submitted",
            submitted_at=datetime(2026, 1, 2, 3, 4, tzinfo=timezone.utc),
            value_json=json.dumps({
                "text": "The complete longitudinal account is visible in the workspace.",
                "researcher_codes": ["Access > delay"],
                "place": "Town centre",
            }),
        )
        db.add(response)
        db.flush()
        target = AnalysisTarget(
            organisation_id=administrator.organisation_id,
            study_id=study.id,
            target_type="activity_response",
            activity_response_id=response.id,
            authorship="researcher",
            created_by_id=administrator.id,
        )
        research_code = ResearchCode(
            organisation_id=administrator.organisation_id,
            study_id=study.id,
            name="Passage trust",
            created_by_id=administrator.id,
        )
        evidence = EvidenceFile(
            organisation_id=administrator.organisation_id,
            study_id=study.id,
            activity_id=activity.id,
            participant_id=participant.id,
            response_id=response.id,
            original_name="entry-notes.pdf",
            stored_name=unique_value("entry-notes"),
            content_type="application/pdf",
        )
        image_evidence = EvidenceFile(
            organisation_id=administrator.organisation_id,
            study_id=study.id,
            activity_id=activity.id,
            participant_id=participant.id,
            response_id=response.id,
            original_name="participant-map.png",
            stored_name=unique_value("participant-map"),
            content_type="image/png",
            scan_status="clean",
        )
        db.add_all([target, research_code, evidence, image_evidence])
        db.flush()
        application = CodeApplication(
            organisation_id=administrator.organisation_id,
            study_id=study.id,
            analysis_target_id=target.id,
            research_code_id=research_code.id,
            applied_by_id=administrator.id,
            anchor_json=text_anchor("The complete longitudinal account is visible in the workspace.", 4, 12),
        )
        db.add(application)
        db.flush()
        other_org = Organisation(name=f"Other {suffix}", slug=f"other-{suffix}".lower())
        db.add(other_org)
        db.flush()
        foreign_user = User(
            organisation_id=other_org.id,
            name="Foreign canvas user",
            email=f"{suffix.lower()}-foreign@example.test",
            role="researcher",
        )
        db.add(foreign_user)
        db.flush()
        other_project = Project(
            organisation_id=other_org.id,
            title="Unauthorised workspace",
            code=f"OTHER-{suffix}".upper(),
            created_by_id=foreign_user.id,
        )
        db.add(other_project)
        db.flush()
        foreign_study = Study(
            organisation_id=other_org.id,
            project_id=other_project.id,
            title="Foreign study",
            code=f"FS-{suffix}".upper(),
            created_by_id=foreign_user.id,
        )
        db.add(foreign_study)
        db.flush()
        foreign_code = ResearchCode(
            organisation_id=other_org.id,
            study_id=foreign_study.id,
            name="Foreign code",
            created_by_id=foreign_user.id,
        )
        db.add(foreign_code)
        db.flush()
        db.commit()
        project_id, participant_id, activity_id, study_id, response_id, target_id, research_code_id, application_id, image_evidence_id, administrator_id, administrator_name, other_project_id, foreign_code_id = project.id, participant.id, activity.id, study.id, response.id, target.id, research_code.id, application.id, image_evidence.id, administrator.id, administrator.name, other_project.id, foreign_code.id

    with client:
        auth()
        overview = client.get(f"/projects/{project_id}/workspace")
        projects = client.get("/projects")
        analysis = client.get(f"/projects/{project_id}/workspace/analysis")
        unfiltered_entries = client.get(f"/projects/{project_id}/workspace/entries")
        blank_participant_entries = client.get(f"/projects/{project_id}/workspace/entries?participant_id=")
        blank_prompt_entries = client.get(f"/projects/{project_id}/workspace/entries?prompt_id=%20%20")
        combined_blank_entries = client.get(f"/projects/{project_id}/workspace/entries?q=complete&participant_id=&prompt_id=")
        filtered_entries = client.get(f"/projects/{project_id}/workspace/entries?participant_id={participant_id}&prompt_id={activity_id}")
        entries = client.get(f"/projects/{project_id}/workspace/entries?code=Access")
        dossier = client.get(f"/participants/{participant_id}")
        assert overview.status_code == 200
        assert "Research workspace" in overview.text
        assert "Analysis journey" in overview.text
        assert all(label in overview.text for label in (
            "Review sources", "Develop analysis", "Compare and test",
            "Conclude and account", "Study analysis tools",
        ))
        for path, label in (
            (f"/studies/{study_id}/codebook", "Codebook"),
            (f"/studies/{study_id}/memos", "Memos"),
            (f"/studies/{study_id}/relationships", "Relationships"),
            (f"/studies/{study_id}/canvas", "Canvas"),
            (f"/studies/{study_id}/findings", "Findings"),
        ):
            assert f'href="{path}">{label}</a>' in overview.text
        assert f'href="/projects/{project_id}/workspace">Research workspace</a>' in projects.text
        assert analysis.status_code == 200
        assert "Analysis" in analysis.text
        assert unfiltered_entries.status_code == 200
        assert 'role="group" aria-label="Review sources"' in unfiltered_entries.text
        assert "Coded passages" in unfiltered_entries.text
        assert 'role="group" aria-label="Review and share"' in unfiltered_entries.text
        assert blank_participant_entries.status_code == 200
        assert blank_prompt_entries.status_code == 200
        assert combined_blank_entries.status_code == 200
        assert filtered_entries.status_code == 200
        assert re.search(rf'<option value="{participant_id}"\s+selected>', filtered_entries.text)
        assert re.search(rf'<option value="{activity_id}"\s+selected>', filtered_entries.text)
        assert entries.status_code == 200
        assert f'href="/participants/{participant_id}"' in entries.text
        assert "Week one" in entries.text
        assert "What changed this week?" in entries.text
        assert "02 Jan 2026, 03:04" in entries.text
        assert "Place:" in entries.text and "Town centre" in entries.text
        assert "The complete longitudinal account is visible in the workspace." in entries.text
        assert "Legacy response label" in entries.text
        assert "Legacy response labels" in entries.text
        assert "Access &gt; delay" in entries.text
        assert 'workspace/entries?code=Access%20%3E%20delay' in entries.text
        assert "Attached evidence" in entries.text and "entry-notes.pdf" in entries.text
        assert "Researcher passage coding" in entries.text
        assert "Passage trust" in entries.text and "complete" in entries.text
        themes_overview = client.get(f'/projects/{project_id}/workspace/themes')
        assert themes_overview.status_code == 200
        assert 'Three distinct analytical records' in themes_overview.text
        assert 'Passage-level coding is not yet supported' not in themes_overview.text
        assert f'href="/studies/{study_id}/codebook">Open codebook</a>' in themes_overview.text
        codebook_page = client.get(f'/studies/{study_id}/codebook')
        assert codebook_page.status_code == 200
        assert 'aria-label="Longitudinal diary analysis tools"' in codebook_page.text
        assert 'aria-current="page">Codebook</a>' in codebook_page.text
        assert 'Codes are not yet applied to text' not in codebook_page.text
        assert f'/workspace/coding?study_id={study_id}&amp;code_id={research_code_id}' in codebook_page.text
        retrieval = client.get(f'/projects/{project_id}/workspace/coding')
        assert retrieval.status_code == 200
        assert 'These are AW researcher CodeApplications' in retrieval.text
        assert 'Passage trust' in retrieval.text and 'complete' in retrieval.text
        assert f'/participants/{participant_id}' in retrieval.text
        assert f'#response-{response_id}' in retrieval.text
        filtered_retrieval = client.get(f'/projects/{project_id}/workspace/coding?study_id={study_id}&code_id={research_code_id}&participant_id={participant_id}&researcher_id={administrator_id}&q=complete')
        assert filtered_retrieval.status_code == 200 and 'complete' in filtered_retrieval.text
        advanced_query = client.get(f'/projects/{project_id}/workspace/queries?study_id={study_id}&include_code_id={research_code_id}&operator=and&participant_id={participant_id}&researcher_id={administrator_id}&relationship_type=')
        assert advanced_query.status_code == 200
        assert 'Advanced qualitative queries' in advanced_query.text
        assert 'Passage trust' in advanced_query.text and 'complete' in advanced_query.text
        assert '1</strong><span>coded applications' in advanced_query.text
        assert '1</strong><span>participant cases' in advanced_query.text
        assert '1</strong><span>source entries' in advanced_query.text
        assert 'frequency nor co-occurrence proves importance' in advanced_query.text
        assert f'#response-{response_id}' in advanced_query.text
        assert client.get(f'/projects/{project_id}/workspace/queries?include_code_id={foreign_code_id}').status_code == 404
        created_finding = post_with_csrf(
            f'/studies/{study_id}/findings',
            data={
                'title': 'Access remains uneven',
                'body': '<script>alert(1)</script> Researcher conclusion requiring mixed evidence.',
            },
            follow_redirects=False,
        )
        assert created_finding.status_code == 303
        with SessionLocal() as db:
            from app.models import AuditEvent, ResearchFinding
            finding = db.scalar(select(ResearchFinding).where(ResearchFinding.study_id == study_id, ResearchFinding.title == 'Access remains uneven'))
            assert finding is not None
            finding_id = finding.id
            assert db.scalar(select(AuditEvent).where(AuditEvent.action == 'research_finding.created', AuditEvent.entity_id == str(finding_id))) is not None
        findings_page = client.get(f'/studies/{study_id}/findings')
        assert findings_page.status_code == 200
        assert 'Access remains uneven' in findings_page.text
        assert '&lt;script&gt;alert(1)&lt;/script&gt; Researcher conclusion requiring mixed evidence.' in findings_page.text
        assert '<script>alert(1)</script>' not in findings_page.text
        assert post_with_csrf(
            f'/studies/{study_id}/findings/{finding_id}/edit',
            data={'title': 'Access remains uneven', 'body': 'Refined researcher conclusion requiring mixed evidence.'},
            follow_redirects=False,
        ).status_code == 303
        assert post_with_csrf(
            f'/studies/{study_id}/findings/{finding_id}/relationships',
            data={'relationship_type': 'supports', 'target_ref': f'code:{foreign_code_id}', 'rationale': 'Forged cross-tenant link'},
            follow_redirects=False,
        ).status_code == 400
        image_analysis = client.get(f'/evidence/{image_evidence_id}/analysis')
        assert image_analysis.status_code == 200 and 'Image-region analysis' in image_analysis.text
        invalid_region = post_with_csrf(f'/evidence/{image_evidence_id}/analysis/regions', data={'x':'0.9','y':'0.1','width':'0.2','height':'0.2','code_ids':str(research_code_id),'annotation_body':''}, follow_redirects=False)
        assert invalid_region.status_code == 400
        created_region = post_with_csrf(f'/evidence/{image_evidence_id}/analysis/regions', data={'x':'0.1','y':'0.2','width':'0.3','height':'0.4','code_ids':str(research_code_id),'annotation_body':'Spatial interpretation'}, follow_redirects=False)
        assert created_region.status_code == 303
        with SessionLocal() as db:
            from app.image_regions import parsed_region
            from app.models import AnalysisTarget, CodeApplication, ResearchAnnotation
            region_target = db.scalar(select(AnalysisTarget).where(AnalysisTarget.evidence_file_id == image_evidence_id))
            assert region_target is not None and parsed_region(region_target.anchor_json) == {'version':1,'type':'image_rectangle','unit':'fraction','x':0.1,'y':0.2,'width':0.3,'height':0.4}
            region_target_id = region_target.id
            assert db.scalar(select(CodeApplication).where(CodeApplication.analysis_target_id == region_target_id)) is not None
            assert db.scalar(select(ResearchAnnotation).where(ResearchAnnotation.analysis_target_id == region_target_id)).body == 'Spatial interpretation'
        rendered_regions = client.get(f'/evidence/{image_evidence_id}/analysis')
        assert 'Spatial interpretation' in rendered_regions.text and 'Passage trust' in rendered_regions.text
        assert 'left 10.0%' in rendered_regions.text and 'width 30.0%' in rendered_regions.text
        assert post_with_csrf(f'/evidence/{image_evidence_id}/analysis/regions/{region_target_id}/delete', follow_redirects=False).status_code == 303
        created_annotation = post_with_csrf(
            f'/studies/{study_id}/responses/{response_id}/annotations',
            data={'start': '4', 'end': '12', 'body': '<script>alert(1)</script> interpretive note'},
            follow_redirects=False,
        )
        assert created_annotation.status_code == 303
        with SessionLocal() as db:
            from app.models import AuditEvent, ResearchAnnotation
            annotation = db.scalar(select(ResearchAnnotation).where(ResearchAnnotation.study_id == study_id))
            assert annotation is not None
            annotation_id = annotation.id
            assert db.scalar(select(AuditEvent).where(AuditEvent.action == 'research_annotation.created', AuditEvent.entity_id == str(annotation_id))) is not None
        annotated = client.get(f"/projects/{project_id}/workspace/entries")
        assert "Researcher annotations" in annotated.text
        assert "&lt;script&gt;alert(1)&lt;/script&gt; interpretive note" in annotated.text
        assert "<script>alert(1)</script>" not in annotated.text
        assert "complete" in annotated.text
        edited_annotation = post_with_csrf(
            f'/studies/{study_id}/annotations/{annotation_id}/edit',
            data={'body': 'Revised analytical interpretation'},
            follow_redirects=False,
        )
        assert edited_annotation.status_code == 303
        assert "Revised analytical interpretation" in client.get(f"/projects/{project_id}/workspace/entries").text
        removed_annotation = post_with_csrf(
            f'/studies/{study_id}/annotations/{annotation_id}/delete',
            follow_redirects=False,
        )
        assert removed_annotation.status_code == 303
        with SessionLocal() as db:
            from app.models import ResearchAnnotation
            assert db.get(ResearchAnnotation, annotation_id) is None
        memos_page = client.get(f'/studies/{study_id}/memos')
        assert memos_page.status_code == 200
        assert f'value="participant:{participant_id}"' in memos_page.text
        assert f'value="response:{response_id}"' in memos_page.text
        assert f'value="analysis_target:{target_id}"' in memos_page.text
        assert f'value="code:{research_code_id}"' in memos_page.text
        created_memo = post_with_csrf(
            f'/studies/{study_id}/memos',
            data={'scope_ref': f'response:{response_id}', 'title': 'Developing interpretation', 'body': '<script>alert(1)</script> Reflexive analytical memo'},
            follow_redirects=False,
        )
        assert created_memo.status_code == 303
        with SessionLocal() as db:
            from app.models import AuditEvent, ResearchMemo
            memo = db.scalar(select(ResearchMemo).where(ResearchMemo.study_id == study_id))
            assert memo is not None and memo.activity_response_id == response_id
            memo_id = memo.id
            assert db.scalar(select(AuditEvent).where(AuditEvent.action == 'research_memo.created', AuditEvent.entity_id == str(memo_id))) is not None
        rendered_memos = client.get(f'/studies/{study_id}/memos')
        assert 'Developing interpretation' in rendered_memos.text
        assert f'/workspace/entries?participant_id={participant_id}&amp;prompt_id={activity_id}#response-{response_id}' in rendered_memos.text
        assert 'aria-current="page">Memos</a>' in rendered_memos.text
        assert '&lt;script&gt;alert(1)&lt;/script&gt; Reflexive analytical memo' in rendered_memos.text
        assert '<script>alert(1)</script>' not in rendered_memos.text
        assert post_with_csrf(f'/studies/{study_id}/memos/{memo_id}/edit', data={'title': 'Refined interpretation', 'body': 'Updated memo'}, follow_redirects=False).status_code == 303
        assert post_with_csrf(f'/studies/{study_id}/memos/{memo_id}/archive', follow_redirects=False).status_code == 303
        assert 'Refined interpretation' not in client.get(f'/studies/{study_id}/memos').text
        archived_memos = client.get(f'/studies/{study_id}/memos?include_archived=true')
        assert 'Refined interpretation' in archived_memos.text and '(archived)' in archived_memos.text
        assert post_with_csrf(f'/studies/{study_id}/memos/{memo_id}/restore', follow_redirects=False).status_code == 303
        relationships_page = client.get(f'/studies/{study_id}/relationships')
        assert relationships_page.status_code == 200
        assert f'value="memo:{memo_id}"' in relationships_page.text
        assert f'value="code:{research_code_id}"' in relationships_page.text
        assert f'value="finding:{finding_id}"' in relationships_page.text
        self_relationship = post_with_csrf(f'/studies/{study_id}/relationships', data={'source_ref':f'code:{research_code_id}','relationship_type':'supports','target_ref':f'code:{research_code_id}','rationale':''}, follow_redirects=False)
        assert self_relationship.status_code == 400
        created_relationship = post_with_csrf(f'/studies/{study_id}/relationships', data={'source_ref':f'memo:{memo_id}','relationship_type':'supports','target_ref':f'code:{research_code_id}','rationale':'<script>alert(1)</script> Interpretive support'}, follow_redirects=False)
        assert created_relationship.status_code == 303
        with SessionLocal() as db:
            from app.models import AnalyticalRelationship, AuditEvent
            relationship = db.scalar(select(AnalyticalRelationship).where(AnalyticalRelationship.study_id == study_id))
            assert relationship is not None and relationship.source_type == 'memo' and relationship.target_type == 'code'
            relationship_id = relationship.id
            assert db.scalar(select(AuditEvent).where(AuditEvent.action == 'analytical_relationship.created', AuditEvent.entity_id == str(relationship_id))) is not None
        rendered_relationships = client.get(f'/studies/{study_id}/relationships')
        assert 'Supports' in rendered_relationships.text
        assert f'href="/studies/{study_id}/memos">Refined interpretation</a>' in rendered_relationships.text
        assert f'href="/studies/{study_id}/codebook">Passage trust</a>' in rendered_relationships.text
        assert 'aria-current="page">Relationships</a>' in rendered_relationships.text
        assert '&lt;script&gt;alert(1)&lt;/script&gt; Interpretive support' in rendered_relationships.text
        assert '<script>alert(1)</script>' not in rendered_relationships.text
        canvas = client.get(f'/studies/{study_id}/canvas')
        assert canvas.status_code == 200
        assert 'Visual analysis canvas' in canvas.text
        assert 'Coded passage · Passage trust · complete' in canvas.text
        assert post_with_csrf(f'/studies/{study_id}/canvas/nodes', data={'object_ref':f'memo:{memo_id}'}, follow_redirects=False).status_code == 303
        assert post_with_csrf(f'/studies/{study_id}/canvas/nodes', data={'object_ref':f'code:{research_code_id}'}, follow_redirects=False).status_code == 303
        assert post_with_csrf(f'/studies/{study_id}/canvas/nodes', data={'object_ref':f'code_application:{application_id}'}, follow_redirects=False).status_code == 303
        assert post_with_csrf(f'/studies/{study_id}/canvas/nodes', data={'object_ref':f'finding:{finding_id}'}, follow_redirects=False).status_code == 303
        assert post_with_csrf(f'/studies/{study_id}/canvas/nodes', data={'object_ref':'code:999999'}, follow_redirects=False).status_code == 404
        assert post_with_csrf(f'/studies/{study_id}/canvas/nodes', data={'object_ref':f'code:{foreign_code_id}'}, follow_redirects=False).status_code == 404
        forged_canvas_relationship = post_with_csrf(
            f'/studies/{study_id}/canvas/relationships',
            data={
                'source_ref': f'code:{research_code_id}',
                'relationship_type': 'supports',
                'target_ref': f'code:{foreign_code_id}',
                'rationale': 'Cross-tenant attempt',
            },
            follow_redirects=False,
        )
        assert forged_canvas_relationship.status_code == 400
        rendered_canvas = client.get(f'/studies/{study_id}/canvas')
        assert 'Refined interpretation' in rendered_canvas.text
        assert 'Coded passage · Passage trust' in rendered_canvas.text and 'complete' in rendered_canvas.text
        assert '&lt;script&gt;alert(1)&lt;/script&gt; Interpretive support' in rendered_canvas.text
        assert '<script>alert(1)</script>' not in rendered_canvas.text
        with SessionLocal() as db:
            from app.models import AnalysisCanvasNode
            memo_node = db.scalar(select(AnalysisCanvasNode).where(AnalysisCanvasNode.object_type == 'memo', AnalysisCanvasNode.object_id == memo_id))
            assert memo_node is not None
            memo_node_id = memo_node.id
        assert post_with_csrf(f'/studies/{study_id}/canvas/nodes/{memo_node_id}/move', data={'x':'320','y':'410'}, follow_redirects=False).status_code == 303
        with SessionLocal() as db:
            from app.models import AnalysisCanvasNode, ResearchMemo
            moved = db.get(AnalysisCanvasNode, memo_node_id)
            assert (moved.x, moved.y) == (320.0, 410.0)
            assert db.get(ResearchMemo, memo_id) is not None
        assert post_with_csrf(f'/studies/{study_id}/canvas/relationships/{relationship_id}/delete', follow_redirects=False).status_code == 303
        finding_link = post_with_csrf(
            f'/studies/{study_id}/findings/{finding_id}/relationships',
            data={
                'relationship_type': 'contradicts',
                'target_ref': f'code_application:{application_id}',
                'rationale': '<script>alert(1)</script> Negative case retained',
            },
            follow_redirects=False,
        )
        assert finding_link.status_code == 303
        with SessionLocal() as db:
            from app.models import AnalyticalRelationship, AuditEvent
            finding_relationship = db.scalar(select(AnalyticalRelationship).where(AnalyticalRelationship.target_type == 'finding', AnalyticalRelationship.target_id == finding_id, AnalyticalRelationship.relationship_type == 'contradicts'))
            assert finding_relationship is not None
            finding_relationship_id = finding_relationship.id
            assert db.scalar(select(AuditEvent).where(AuditEvent.action == 'analytical_relationship.created', AuditEvent.entity_id == str(finding_relationship_id))) is not None
        rendered_findings = client.get(f'/studies/{study_id}/findings')
        assert 'Contradicts' in rendered_findings.text
        assert 'Coded passage · Passage trust' in rendered_findings.text and 'complete' in rendered_findings.text
        assert '&lt;script&gt;alert(1)&lt;/script&gt; Negative case retained' in rendered_findings.text
        assert '<script>alert(1)</script>' not in rendered_findings.text
        assert post_with_csrf(
            f'/studies/{study_id}/findings/{finding_id}/relationships/{finding_relationship_id}/delete',
            follow_redirects=False,
        ).status_code == 303
        canvas_created_relationship = post_with_csrf(
            f'/studies/{study_id}/canvas/relationships',
            data={
                'source_ref': f'code:{research_code_id}',
                'relationship_type': 'explains',
                'target_ref': f'code_application:{application_id}',
                'rationale': 'Canvas-created rationale',
            },
            follow_redirects=False,
        )
        assert canvas_created_relationship.status_code == 303
        with SessionLocal() as db:
            from app.models import AnalyticalRelationship, AuditEvent
            canvas_relationship = db.scalar(select(AnalyticalRelationship).where(AnalyticalRelationship.relationship_type == 'explains', AnalyticalRelationship.study_id == study_id))
            assert canvas_relationship is not None
            canvas_relationship_id = canvas_relationship.id
            assert db.scalar(select(AuditEvent).where(AuditEvent.action == 'analytical_relationship.created', AuditEvent.entity_id == str(canvas_relationship_id))) is not None
        assert 'Canvas-created rationale' in client.get(f'/studies/{study_id}/canvas').text
        assert post_with_csrf(f'/studies/{study_id}/canvas/relationships/{canvas_relationship_id}/delete', follow_redirects=False).status_code == 303
        assert post_with_csrf(f'/studies/{study_id}/canvas/nodes/{memo_node_id}/delete', follow_redirects=False).status_code == 303
        assert post_with_csrf(f'/studies/{study_id}/findings/{finding_id}/lifecycle/archive', follow_redirects=False).status_code == 303
        archived_findings = client.get(f'/studies/{study_id}/findings?include_archived=true')
        assert 'Access remains uneven' in archived_findings.text and 'Archived' in archived_findings.text
        assert post_with_csrf(f'/studies/{study_id}/findings/{finding_id}/lifecycle/restore', follow_redirects=False).status_code == 303
        with SessionLocal() as db:
            from app.models import AnalysisCanvasNode, AnalyticalRelationship, ResearchMemo
            assert db.get(AnalysisCanvasNode, memo_node_id) is None
            assert db.get(AnalyticalRelationship, relationship_id) is None
            assert db.get(ResearchMemo, memo_id) is not None
        with SessionLocal() as db:
            from app.models import ResearchCode
            archived_code = db.get(ResearchCode, research_code_id)
            archived_code.archived_at = now()
            archived_code.archived_by_id = administrator_id
            db.commit()
        archived_retrieval = client.get(f'/projects/{project_id}/workspace/coding?code_id={research_code_id}')
        assert 'Passage trust (archived)' in archived_retrieval.text and 'complete' in archived_retrieval.text
        history = client.get(f'/projects/{project_id}/workspace/audit')
        assert history.status_code == 200
        assert 'Analysis history' in history.text
        assert 'Research Finding · Created' in history.text
        assert f'href="/studies/{study_id}/findings#finding-{finding_id}">Access remains uneven</a>' in history.text
        assert 'Analytical Relationship · Removed' in history.text
        assert administrator_name in history.text
        assert 'The complete longitudinal account is visible in the workspace.' not in history.text
        filtered_history = client.get(f'/projects/{project_id}/workspace/audit?study_id={study_id}&actor_user_id={administrator_id}&action_family=research_finding&entity_type=research_finding')
        assert filtered_history.status_code == 200
        assert 'Research Finding · Created' in filtered_history.text
        assert 'Analytical Relationship · Removed' not in filtered_history.text
        assert client.get(f'/projects/{project_id}/workspace/audit?study_id=999999').status_code == 404
        assert client.get(f'/projects/{project_id}/workspace/audit?actor_user_id=999999').status_code == 404
        assert client.get(f'/projects/{project_id}/workspace/audit?date_from=not-a-date').status_code == 422
        assert dossier.status_code == 200
        assert "Longitudinal research timeline" in dossier.text
        assert client.get(f"/projects/{other_project_id}/workspace").status_code == 404
        assert client.get(f"/projects/{other_project_id}/workspace/analysis").status_code == 404
        assert client.get(f"/projects/{other_project_id}/workspace/ask-ai").status_code == 404
        assert client.get(f"/projects/{other_project_id}/workspace/audit").status_code == 404
        for filter_name, label in (("participant_id", "Participant"), ("prompt_id", "Prompt")):
            for invalid_id in ("invalid", "0", "-1"):
                invalid = client.get(f"/projects/{project_id}/workspace/entries?{filter_name}={invalid_id}")
                assert invalid.status_code == 422
                assert f"{label} must be a positive integer." in invalid.text

    with client:
        client.cookies.clear()
        assert client.get(f"/projects/{project_id}/workspace", follow_redirects=False).status_code == 303


def test_repeatable_activity_keeps_distinct_entries_and_reuses_only_the_same_key():
    from app.models import Activity, ActivityResponse

    context = _prepare_participant_api_activity_response_context('repeatable-entries')
    with SessionLocal() as db:
        activity = db.get(Activity, context['activity_id'])
        assert activity is not None
        activity.allow_multiple_entries = True
        db.commit()

    headers = {'Authorization': f"Bearer {context['api_token']}", 'Idempotency-Key': 'repeatable-entry-one'}
    with client:
        first = client.post(
            f"/api/v1/participant/activities/{context['activity_id']}/submit",
            json={'answer': 'first diary entry', 'choices': []}, headers=headers,
        )
        assert first.status_code == 200
        retry = client.post(
            f"/api/v1/participant/activities/{context['activity_id']}/submit",
            json={'answer': 'first diary entry', 'choices': []}, headers=headers,
        )
        assert retry.status_code == 200
        assert retry.json()['response_id'] == first.json()['response_id']
        second = client.post(
            f"/api/v1/participant/activities/{context['activity_id']}/submit",
            json={'answer': 'second diary entry', 'choices': []},
            headers={'Authorization': f"Bearer {context['api_token']}", 'Idempotency-Key': 'repeatable-entry-two'},
        )
        assert second.status_code == 200
        assert second.json()['response_id'] != first.json()['response_id']
        activities = client.get('/api/v1/participant/activities', headers={'Authorization': f"Bearer {context['api_token']}"})
        item = next(row for row in activities.json()['data'] if row['activity_id'] == context['activity_id'])
        assert item['allow_multiple_entries'] is True
        assert item['submitted_entry_count'] == 2

    with SessionLocal() as db:
        rows = list(db.scalars(select(ActivityResponse).where(
            ActivityResponse.activity_id == context['activity_id'],
            ActivityResponse.participant_id == context['participant_id'],
        ).order_by(ActivityResponse.id)))
        assert len(rows) == 2
        assert all(row.status == 'submitted' for row in rows)
        assert [json.loads(row.value_json)['answer'] for row in rows] == ['first diary entry', 'second diary entry']


def test_participant_location_is_opt_in_scoped_and_idempotent():
    from app.models import Activity, ActivityResponse

    context = _prepare_participant_api_activity_response_context('participant-location')
    with SessionLocal() as db:
        activity = db.get(Activity, context['activity_id'])
        assert activity is not None
        assert activity.allow_participant_location is False

    location = {
        'latitude': 51.5074,
        'longitude': -0.1278,
        'accuracy_metres': 12.5,
        'source': 'device',
        'captured_at': '2026-08-27T12:00:00Z',
    }
    headers = {'Authorization': f"Bearer {context['api_token']}", 'Idempotency-Key': 'location-entry-one'}
    with client:
        rejected = client.post(f"/api/v1/participant/activities/{context['activity_id']}/submit", json={'answer': 'entry', 'location': location}, headers=headers)
        assert rejected.status_code == 400

    with SessionLocal() as db:
        activity = db.get(Activity, context['activity_id'])
        assert activity is not None
        activity.allow_participant_location = True
        activity.allow_multiple_entries = True
        db.commit()

    with client:
        first = client.post(f"/api/v1/participant/activities/{context['activity_id']}/submit", json={'answer': 'entry one', 'location': location}, headers=headers)
        assert first.status_code == 200
        retry = client.post(f"/api/v1/participant/activities/{context['activity_id']}/submit", json={'answer': 'entry one', 'location': location}, headers=headers)
        assert retry.status_code == 200
        assert retry.json()['response_id'] == first.json()['response_id']
        invalid = client.post(f"/api/v1/participant/activities/{context['activity_id']}/submit", json={'answer': 'bad coordinate', 'location': {**location, 'latitude': 91}}, headers={'Authorization': f"Bearer {context['api_token']}", 'Idempotency-Key': 'location-entry-two'})
        assert invalid.status_code == 422
        history = client.get('/api/v1/participant/submissions', headers={'Authorization': f"Bearer {context['api_token']}"})
        assert history.status_code == 200
        assert history.json()['data'][0]['location'] == location

    with SessionLocal() as db:
        rows = list(db.scalars(select(ActivityResponse).where(
            ActivityResponse.activity_id == context['activity_id'],
            ActivityResponse.participant_id == context['participant_id'],
        )))
        assert len(rows) == 1
        assert rows[0].location_latitude == location['latitude']
        assert rows[0].location_longitude == location['longitude']


def test_study_protocol_builder_separates_method_layers_and_exposes_repeatable_control():
    with client:
        auth()
        page = client.get('/studies/1')
        assert page.status_code == 200
        assert 'Research philosophy / paradigm' in page.text
        assert 'Research design / methodology' in page.text
        assert 'Evidence / data collection' in page.text
        assert 'Analysis' in page.text
        assert 'Add a theoretical or specialist framework, if relevant' in page.text
        assert 'Not yet decided' in page.text
        assert 'Choose an approach' not in page.text
        assert 'Controlled primary methodology' not in page.text
        assert 'Advanced methodology options' not in page.text
        assert 'name="allow_multiple_entries"' in page.text
        assert 'Allow multiple participant entries' in page.text


def test_protocol_builder_renders_complete_decision_support_without_narrow_radio_grid_content():
    from app.main import protocol_builder_options

    options = protocol_builder_options()
    expected_groups = {
        'research_philosophies',
        'research_designs',
        'evidence_methods',
        'analysis_approaches',
        'theoretical_orientations',
    }
    assert set(options) == expected_groups
    for group in expected_groups:
        assert options[group]
        assert all(item['label'] and item['description'] and item['supports'] for item in options[group])

    with client:
        auth()
        page = client.get('/studies/1')

    assert page.status_code == 200
    assert 'class="methodology-choice"' in page.text
    assert 'class="methodology-choice__content"' in page.text
    assert 'Typically supports:' in page.text
    assert 'Knowledge is understood as socially situated and constructed' in page.text
    assert 'post-positivist work also recognises uncertainty' in page.text
    assert 'purposeful combinations of qualitative and quantitative methods' in page.text


def test_methodology_choices_and_study_summary_values_use_overflow_safe_layouts():
    css = Path('app/static/app.css').read_text()

    assert 'grid-template-columns: repeat(auto-fit, minmax(min(100%, 12rem), 1fr));' in css
    assert '.summary-value {' in css
    assert 'overflow-wrap: anywhere;' in css
    assert '.methodology-choice {' in css
    assert 'grid-template-columns: 1.2rem minmax(0, 1fr);' in css
    assert '.methodology-choice__content {' in css
    assert 'grid-template-columns: repeat(auto-fit, minmax(min(100%, 30rem), 1fr));' in css


def test_canonical_methodology_dimensions_preserve_legacy_and_derive_ai_mapping():
    from app.models import Study, StudyMethodologyConfiguration

    with SessionLocal() as db:
        study = db.get(Study, 1)
        assert study is not None
        configuration = db.scalar(select(StudyMethodologyConfiguration).where(StudyMethodologyConfiguration.study_id == study.id))
        if configuration is None:
            configuration = StudyMethodologyConfiguration(organisation_id=study.organisation_id, study_id=study.id)
            db.add(configuration)
        configuration.research_approaches_json = '["ethnography"]'
        db.commit()

    with client:
        auth()
        response = post_with_csrf('/studies/1/methodology-configuration', data={
            'research_philosophy': 'pragmatist',
            'research_design': 'mixed_methods',
            'evidence_methods': ['interviews', 'diaries', 'photos'],
            'analysis_approaches': ['mixed_methods_integration'],
            'theoretical_orientations': ['feminist'],
            'research_questions': 'How can a local service improve?',
            'protocol_reference': 'CANONICAL-UX-1',
            'protocol_version': '1.0',
            'sampling_approach': 'Purposive sampling',
            'data_collection_plan': 'Interviews and repeated diaries',
            'researcher_confirmation': 'true',
        }, follow_redirects=False)
        assert response.status_code == 303
        page = client.get('/studies/1')
        assert 'Research philosophy / paradigm' in page.text
        assert 'Legacy methodology metadata' in page.text

    with SessionLocal() as db:
        configuration = db.scalar(select(StudyMethodologyConfiguration).where(StudyMethodologyConfiguration.study_id == 1))
        assert configuration is not None
        assert configuration.research_philosophy == 'pragmatist'
        assert configuration.research_design == 'mixed_methods'
        assert configuration.primary_methodology_id == 'M21'
        assert configuration.research_approaches_json == '["ethnography"]'


def test_ambiguous_canonical_methodology_requires_clarification_before_ai_support():
    with client:
        auth()
        created = post_with_csrf('/projects/1/studies', data={
            'title': unique_value('Ambiguous methodology'),
            'code': unique_value('ambiguous-method').upper(),
            'description': '',
            'methodology': 'diary',
            'status_value': 'draft',
        }, follow_redirects=False)
        assert created.status_code == 303
        response = post_with_csrf(f"{created.headers['location']}/methodology-configuration", data={
            'research_philosophy': 'not_specified',
            'research_design': 'not_specified',
            'research_questions': 'An intentionally broad question',
            'protocol_reference': 'AMBIGUOUS-UX-1',
            'protocol_version': '1.0',
            'sampling_approach': 'To be confirmed',
            'data_collection_plan': 'To be confirmed',
            'ai_enabled': 'true',
            'allowed_ai_tasks': 'retrieval',
            'researcher_confirmation': 'true',
        }, follow_redirects=False)
        assert response.status_code == 400
        assert 'Choose a more specific design or analysis before enabling it.' in response.text


@pytest.mark.parametrize(
    ('design', 'analysis', 'expected_id', 'expected_name'),
    [
        ('ethnography', [], 'M03', 'Ethnography and participant observation'),
        ('case_study', [], 'M05', 'Qualitative case study'),
        ('grounded_theory', [], 'M06', 'Grounded theory'),
        ('phenomenological', [], 'M15', 'Phenomenological inquiry and interpretative phenomenological analysis'),
        ('narrative_inquiry', [], 'M12', 'Narrative inquiry and narrative analysis'),
        ('participatory_action', [], 'M20', 'Participatory, action, co-produced and engaged research'),
        ('mixed_methods', [], 'M21', 'Mixed methods and triangulation'),
        ('not_specified', ['reflexive_thematic'], 'M08', 'Reflexive thematic analysis'),
        ('not_specified', ['codebook_thematic'], 'M09', 'Codebook and coding-reliability thematic analysis'),
        ('not_specified', ['content_analysis'], 'M10', 'Qualitative content analysis'),
        ('not_specified', ['framework_analysis'], 'M11', 'Framework method / framework analysis'),
        ('not_specified', ['grounded_theory_analysis'], 'M06', 'Grounded theory'),
        ('not_specified', ['ipa'], 'M15', 'Phenomenological inquiry and interpretative phenomenological analysis'),
        ('not_specified', ['narrative_analysis'], 'M12', 'Narrative inquiry and narrative analysis'),
        ('not_specified', ['discourse_analysis'], 'M14', 'Discourse analysis and critical discourse analysis'),
        ('not_specified', ['critical_discourse_analysis'], 'M14', 'Discourse analysis and critical discourse analysis'),
        ('not_specified', ['conversation_analysis'], 'M13', 'Conversation analysis'),
        ('not_specified', ['mixed_methods_integration'], 'M21', 'Mixed methods and triangulation'),
    ],
)
def test_canonical_methodology_mapping_matches_published_controlled_library(design, analysis, expected_id, expected_name):
    from app.main import controlled_methodology_for_design
    from app.methodology import get_methodology

    assert controlled_methodology_for_design(design, analysis) == expected_id
    record = get_methodology(expected_id)
    assert record['name'] == expected_name
    assert 'retrieval' in record['allowed_ai_tasks']
    assert record['provenance']


def test_ambiguous_canonical_methodology_never_invents_a_controlled_mapping():
    from app.main import controlled_methodology_for_design

    assert controlled_methodology_for_design('evaluation', ['descriptive_statistics']) == ''
    assert controlled_methodology_for_design('not_specified', ['reflexive_thematic', 'framework_analysis']) == ''


def test_canonical_change_clears_stale_grounding_and_preserves_legacy_provenance():
    from app.db import SessionLocal
    from app.methodology import MethodologyGateViolation, study_grounding
    from app.models import StudyMethodologyConfiguration

    with client:
        auth()
        created = post_with_csrf('/projects/1/studies', data={
            'title': unique_value('Stale grounding'), 'code': unique_value('stale-grounding').upper(),
            'description': '', 'methodology': 'diary', 'status_value': 'draft',
        }, follow_redirects=False)
        study_id = int(created.headers['location'].rsplit('/', 1)[-1])
        initial = post_with_csrf(f'/studies/{study_id}/methodology-configuration', data={
            'research_philosophy': 'interpretivist_constructivist', 'research_design': 'not_specified',
            'research_questions': 'How are local experiences interpreted?', 'protocol_reference': 'STALE-1',
            'protocol_version': '1.0', 'sampling_approach': 'Purposive', 'data_collection_plan': 'Diary entries',
            'analysis_approaches': 'reflexive_thematic', 'ai_enabled': 'true', 'allowed_ai_tasks': 'retrieval',
            'researcher_confirmation': 'true',
        }, follow_redirects=False)
        assert initial.status_code == 303
        cleared = post_with_csrf(f'/studies/{study_id}/methodology-configuration', data={
            'research_philosophy': 'pragmatist', 'research_design': 'evaluation',
            'research_questions': 'What outcomes are measurable?', 'protocol_reference': 'STALE-2',
            'protocol_version': '1.1', 'sampling_approach': 'Defined evaluation sample',
            'data_collection_plan': 'Structured measures', 'analysis_approaches': 'descriptive_statistics',
            'researcher_confirmation': 'true',
        }, follow_redirects=False)
        assert cleared.status_code == 303
        with SessionLocal() as db:
            configuration = db.scalar(select(StudyMethodologyConfiguration).where(StudyMethodologyConfiguration.study_id == study_id))
            assert configuration is not None
            assert configuration.primary_methodology_id == ''
            assert configuration.ai_enabled is False
            assert configuration.allowed_ai_tasks_json == '[]'
            with pytest.raises(MethodologyGateViolation, match='AI support is not enabled'):
                study_grounding(configuration, 'retrieval')


def test_legacy_methodology_labels_remain_provenance_and_are_not_revalidated():
    from app.db import SessionLocal
    from app.models import StudyMethodologyConfiguration

    with client:
        auth()
        created = post_with_csrf('/projects/1/studies', data={
            'title': unique_value('Legacy metadata'), 'code': unique_value('legacy-metadata').upper(),
            'description': '', 'methodology': 'diary', 'status_value': 'draft',
        }, follow_redirects=False)
        study_id = int(created.headers['location'].rsplit('/', 1)[-1])
        with SessionLocal() as db:
            db.add(StudyMethodologyConfiguration(
                organisation_id=1, study_id=study_id, primary_methodology_id='M03',
                methodology_variant='longitudinal diary',
                secondary_methodologies_json='["longitudinal diary", "photo elicitation"]',
                research_approaches_json='["ethnography"]', researcher_confirmed_at=now(),
            ))
            db.commit()
        saved = post_with_csrf(f'/studies/{study_id}/methodology-configuration', data={
            'research_philosophy': 'interpretivist_constructivist', 'research_design': 'case_study',
            'research_questions': 'How does this bounded case develop?', 'protocol_reference': 'LEGACY-1',
            'protocol_version': '1.0', 'sampling_approach': 'Case-based', 'data_collection_plan': 'Records and diaries',
            'researcher_confirmation': 'true',
        }, follow_redirects=False)
        assert saved.status_code == 303
        with SessionLocal() as db:
            configuration = db.scalar(select(StudyMethodologyConfiguration).where(StudyMethodologyConfiguration.study_id == study_id))
            assert configuration is not None
            assert configuration.primary_methodology_id == 'M05'
            assert configuration.methodology_variant == ''
            assert configuration.secondary_methodologies_json == '[]'
            legacy = json.loads(configuration.legacy_methodology_json)['pre_0021_controlled_methodology']
            assert legacy['methodology_variant'] == 'longitudinal diary'
            assert legacy['secondary_methodologies_json'] == '["longitudinal diary", "photo elicitation"]'
            assert configuration.research_approaches_json == '["ethnography"]'


def test_new_methodology_form_defaults_to_not_specified_without_implicit_ethnography():
    from app.db import SessionLocal
    from app.models import StudyMethodologyConfiguration

    with client:
        auth()
        created = post_with_csrf('/projects/1/studies', data={
            'title': unique_value('Unspecified defaults'), 'code': unique_value('unspecified-defaults').upper(),
            'description': '', 'methodology': 'diary', 'status_value': 'draft',
        }, follow_redirects=False)
        location = created.headers['location']
        page = client.get(location)
        philosophy_fieldset = re.search(r'<fieldset class="field"><legend>Research philosophy / paradigm</legend>.*?</fieldset>', page.text, re.DOTALL)
        assert philosophy_fieldset is not None
        assert 'value="not_specified" checked' in philosophy_fieldset.group(0)
        assert 'value="interpretivist_constructivist" checked' not in philosophy_fieldset.group(0)
        design_select = re.search(r'<select id="research-design".*?</select>', page.text, re.DOTALL)
        assert design_select is not None
        assert '<option value="not_specified" selected>Not specified / not sure</option>' in design_select.group(0)
        assert '<option value="ethnography" selected' not in design_select.group(0)
        for control_name in ('evidence_methods', 'analysis_approaches', 'theoretical_orientations'):
            controls = re.findall(rf'<input[^>]+name="{control_name}"[^>]*>', page.text)
            assert controls and not any('checked' in control for control in controls)
        study_id = int(location.rsplit('/', 1)[-1])
        saved = post_with_csrf(f'/studies/{study_id}/methodology-configuration', data={
            'research_philosophy': 'not_specified', 'research_design': 'not_specified',
            'research_questions': 'To be refined', 'protocol_reference': 'UNSPECIFIED-1', 'protocol_version': '1.0',
            'sampling_approach': 'To be refined', 'data_collection_plan': 'To be refined',
            'researcher_confirmation': 'true',
        }, follow_redirects=False)
        assert saved.status_code == 303
        with SessionLocal() as db:
            configuration = db.scalar(select(StudyMethodologyConfiguration).where(StudyMethodologyConfiguration.study_id == study_id))
            assert configuration is not None
            assert configuration.research_philosophy == 'not_specified'
            assert configuration.research_design == 'not_specified'
            assert configuration.evidence_methods_json == '[]'
            assert configuration.analysis_approaches_json == '[]'
            assert configuration.theoretical_orientations_json == '[]'
            assert configuration.primary_methodology_id == ''


def test_study_consent_display_uses_current_study_status_and_preserves_history():
    from types import SimpleNamespace
    from app.main import study_consent_display

    active_invitation = SimpleNamespace(accepted_at=now(), revoked_at=None, expires_at=now() + timedelta(days=1))
    enrolled = SimpleNamespace(status='enrolled')
    active_participant = SimpleNamespace(status='active', consent_status='granted')
    assert study_consent_display(enrolled, active_participant, active_invitation)['label'] == 'Consented for this study'

    withdrawn_participant = SimpleNamespace(status='withdrawn', consent_status='withdrawn')
    withdrawn = study_consent_display(enrolled, withdrawn_participant, active_invitation)
    assert withdrawn['label'] == 'Withdrawn'
    assert withdrawn['historical_acceptance']

    pending = study_consent_display(enrolled, active_participant, SimpleNamespace(accepted_at=None, revoked_at=None, expires_at=now() + timedelta(days=1)))
    assert pending['label'] == 'Awaiting study consent'
    revoked = study_consent_display(enrolled, active_participant, SimpleNamespace(accepted_at=now(), revoked_at=now(), expires_at=now() + timedelta(days=1)))
    assert revoked['label'] == 'Revoked'
    expired = study_consent_display(enrolled, active_participant, SimpleNamespace(accepted_at=now(), revoked_at=None, expires_at=now() - timedelta(days=1)))
    assert expired['label'] == 'Expired'
    # A granted participant is not automatically consented in another study.
    assert study_consent_display(enrolled, active_participant, None)['invitation_label'] == 'Not sent'


def test_study_participant_consent_display_uses_current_enrolment_not_historical_acceptance():
    from app.db import SessionLocal
    from app.models import Participant, ParticipantInvitation, StudyEnrolment

    with client:
        auth()
        first = post_with_csrf('/projects/1/studies', data={
            'title': unique_value('Consent display one'), 'code': unique_value('consent-display-one').upper(),
            'description': '', 'methodology': 'diary', 'status_value': 'draft',
        }, follow_redirects=False)
        second = post_with_csrf('/projects/1/studies', data={
            'title': unique_value('Consent display two'), 'code': unique_value('consent-display-two').upper(),
            'description': '', 'methodology': 'diary', 'status_value': 'draft',
        }, follow_redirects=False)
        first_study_id = int(first.headers['location'].rsplit('/', 1)[-1])
        second_study_id = int(second.headers['location'].rsplit('/', 1)[-1])
        with SessionLocal() as db:
            participant_row = Participant(
                organisation_id=1, reference=unique_value('CONSENT').upper(), name='Consent display participant',
                status='active', consent_status='granted', communication_preference='email', created_by_id=1,
            )
            db.add(participant_row); db.flush()
            participant_id = participant_row.id
            db.add_all([
                StudyEnrolment(organisation_id=1, study_id=first_study_id, participant_id=participant_id, status='enrolled'),
                StudyEnrolment(organisation_id=1, study_id=second_study_id, participant_id=participant_id, status='enrolled'),
                ParticipantInvitation(
                    organisation_id=1, participant_id=participant_id, study_id=first_study_id,
                    token_hash=unique_value('consent-display-token'), expires_at=now() + timedelta(days=1),
                    accepted_at=now(), invited_by_id=1,
                ),
            ])
            db.commit()
        accepted = client.get(f'/studies/{first_study_id}')
        assert 'Consented for this study' in accepted.text
        with SessionLocal() as db:
            enrolment = db.scalar(select(StudyEnrolment).where(
                StudyEnrolment.study_id == first_study_id,
                StudyEnrolment.participant_id == participant_id,
            ))
            invitation = db.scalar(select(ParticipantInvitation).where(
                ParticipantInvitation.study_id == first_study_id,
                ParticipantInvitation.participant_id == participant_id,
            ))
            assert enrolment is not None and invitation is not None
            enrolment.status = 'withdrawn'
            invitation.revoked_at = now()
            db.commit()
        withdrawn = client.get(f'/studies/{first_study_id}')
        assert 'Withdrawn' in withdrawn.text
        assert 'Previously accepted on' in withdrawn.text
        assert 'Consented for this study' not in withdrawn.text
        other_study = client.get(f'/studies/{second_study_id}')
        assert 'Awaiting study consent' in other_study.text
        assert 'Consented for this study' not in other_study.text


def test_research_ai_budget_controls_are_owner_scoped_csrf_protected_and_off_by_default():
    from app.models import ResearchAIBudget
    with client:
        client.cookies.clear(); auth()
        assert client.get('/research-ai-usage').status_code == 200
        assert client.post('/research-ai-usage',data={'study_id':0,'monthly_usd':'5.00'}).status_code == 422
        assert client.post('/research-ai-usage',data={'csrf_token':'wrong','study_id':0,'monthly_usd':'5.00'}).status_code == 403
        assert post_with_csrf('/research-ai-usage',data={'study_id':0,'monthly_usd':'5.00'},follow_redirects=False).status_code == 303
        with SessionLocal() as db:
            row=db.scalar(select(ResearchAIBudget).where(ResearchAIBudget.study_id.is_(None)))
            assert row.limit_microusd == 5_000_000 and not row.enabled
        assert post_with_csrf('/research-ai-usage',data={'study_id':999999,'monthly_usd':'5.00'}).status_code == 404
        for value in ('NaN','-1','1001','1.001'):
            assert post_with_csrf('/research-ai-usage',data={'study_id':0,'monthly_usd':value}).status_code == 422


def test_bedrock_http_request_requires_completed_ai_governance(monkeypatch):
    from unittest.mock import Mock
    import app.main as application
    from tests.test_research_assistant import methodology_configuration
    from app.research_assistant import methodology_decision
    provider=Mock();provider.name='bedrock';provider.model='fictional-test'
    monkeypatch.setattr(application,'provider_from_settings',lambda _:provider)
    monkeypatch.setattr(application,'methodology_decision',lambda *_:methodology_decision(methodology_configuration(),'retrieval','bus'))
    with client:
        client.cookies.clear();auth()
        with SessionLocal() as db:
            from app.models import Study, StudyGovernance
            study=db.scalar(select(Study).order_by(Study.id));study_id,project_id=study.id,study.project_id
            g=db.scalar(select(StudyGovernance).where(StudyGovernance.study_id==study_id))
            if g:g.ai_features_disclosed=False;db.commit()
        result=post_with_csrf(f'/projects/{project_id}/workspace/ask-ai',data={'study_id':study_id,'question':'Fictional bus question','task':'retrieval'})
        assert result.status_code==200 and 'completed governance and approved AI disclosure' in result.text
        provider.with_scope.assert_not_called();provider.answer.assert_not_called()
