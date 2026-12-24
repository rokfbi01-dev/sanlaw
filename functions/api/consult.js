/* ══════════════════════════════════════════════════════════════
   상담 신청 접수 — /api/consult   (2026-12-09, Formspree 대체)
   ──────────────────────────────────────────────────────────────
   홈 상담폼·계산기 견적서 신청폼의 내용을 받아 Cloudflare 메일 발송으로
   사무소 Gmail 한 곳에만 보낸다. 이 기능 자체는 아무것도 보관하지 않는다.

   필요한 설정(Cloudflare Pages 프로젝트 → 설정 → 변수 및 비밀)
     CF_ACCOUNT_ID   (변수)  Cloudflare 계정 ID
     CF_EMAIL_TOKEN  (비밀)  API 토큰 — 권한 「Email Sending: Edit」
   사전 조건: sanlaw.co.kr 「이메일 라우팅」 켜기 + 받는 주소(아래 TO) 인증
   ══════════════════════════════════════════════════════════════ */

const TO = 'rokfbi01@gmail.com';
const FROM = 'consult@sanlaw.co.kr';
const API = 'https://api.cloudflare.com/client/v4/accounts/';
const MAX_FILES = 5;
const MAX_FILE = 10 * 1024 * 1024;         // 파일 1개 10MB
const MAX_TOTAL = 15 * 1024 * 1024;        // 첨부 합계 15MB (base64로 늘어나도 25MiB 안쪽)
const OK_EXT = /\.(pdf|jpe?g|png|docx?)$/i;

const s = (v, n) => (typeof v === 'string' ? v : '').replace(/\r\n?/g, '\n').trim().slice(0, n);
const esc = t => t.replace(/[&<>"]/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' }[c]));

function b64(buf) {
  const u = new Uint8Array(buf);
  if (typeof u.toBase64 === 'function') return u.toBase64();
  let out = '';
  for (let i = 0; i < u.length; i += 0x8000) out += String.fromCharCode.apply(null, u.subarray(i, i + 0x8000));
  return btoa(out);
}

function kst() {
  const d = new Date(Date.now() + 9 * 3600 * 1000);
  return d.toISOString().slice(0, 16).replace('T', ' ');
}

function page(ok, msg, code) {
  const title = ok ? '상담 신청이 접수되었습니다' : '상담 신청을 보내지 못했습니다';
  return `<!DOCTYPE html><html lang="ko"><head><meta charset="UTF-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>${title} | 산 법무사 김재섭 행정사 사무소</title>
<link rel="stylesheet" crossorigin href="https://cdn.jsdelivr.net/gh/orioncactus/pretendard@v1.3.9/dist/web/static/pretendard.min.css">
<style>body{margin:0;min-height:100vh;display:flex;align-items:center;justify-content:center;background:#fffdf9;font-family:'Pretendard',sans-serif;color:#2b2b2b;padding:20px;box-sizing:border-box;word-break:keep-all}
.box{max-width:460px;width:100%;background:#fbf8f1;border:1px solid #e0d6c2;border-radius:14px;padding:30px 26px;text-align:center;box-shadow:0 10px 30px rgba(0,0,0,.08)}
h1{font-size:21px;margin:6px 0 12px;color:${ok ? '#2f6a47' : '#9c3a22'}}p{font-size:15px;line-height:1.75;margin:8px 0;color:#4a4238}
a.b{display:inline-block;margin:14px 6px 0;padding:12px 20px;border-radius:9px;text-decoration:none;font-weight:700;font-size:15px}
.h{background:#a86b1f;color:#fff}.k{background:#FEE500;color:#3c1e1e}.t{background:#f1e9da;color:#7a5230}</style></head>
<body><div class="box"><div style="font-size:34px">${ok ? '✅' : '⚠️'}</div><h1>${title}</h1><p>${msg}</p>
${code ? '<p style="font-size:12px;color:#9a8f7d">오류 코드 ' + esc(String(code)) + '</p>' : ''}<a class="b h" href="/">홈으로</a>${ok ? '' : '<a class="b k" href="https://pf.kakao.com/_znJqX/chat">카카오톡 상담</a><a class="b t" href="tel:01037480825">전화 010-3748-0825</a>'}
</div></body></html>`;
}

function reply(req, ok, status, msg, code) {
  const json = (req.headers.get('Accept') || '').includes('application/json');
  if (json) return new Response(JSON.stringify({ ok, error: ok ? undefined : msg, code: code || undefined }), {
    status, headers: { 'Content-Type': 'application/json; charset=utf-8', 'Cache-Control': 'no-store' } });
  // 화면용 응답은 200으로 돌려준다 — 5xx를 보내면 Cloudflare가 자체 영문 오류 화면으로 바꿔 버린다
  return new Response(page(ok, msg, code), { status: 200, headers: { 'Content-Type': 'text/html; charset=utf-8', 'Cache-Control': 'no-store' } });
}

export async function onRequestPost({ request, env }) {
  const fail = m => reply(request, false, 400, m);
  const ACC = String(env.CF_ACCOUNT_ID || '').trim();          // 붙여 넣을 때 섞인 빈칸·줄바꿈 제거
  const TOKEN = String(env.CF_EMAIL_TOKEN || '').trim();
  if (!ACC || !TOKEN) return reply(request, false, 503, '서버 설정이 아직 끝나지 않았습니다. 전화나 카카오톡으로 연락해 주십시오.');

  let fd;
  try { fd = await request.formData(); } catch (e) { return fail('보내신 내용을 읽지 못했습니다. 다시 시도해 주십시오.'); }

  if (s(fd.get('_gotcha'), 200)) return reply(request, true, 200, '');          // 자동 등록 프로그램 — 조용히 버린다

  /* ── 자동 등록 프로그램 거르기 (2026-12-24) ──
     ① 우리 홈페이지가 아닌 곳에서 보낸 신청은 받지 않는다.
     ② 화면에 보이지 않는 「감지된분야」 칸에는 우리 화면이 한글 분야 이름만 넣는다. 한글이 없는 글자가 들어 있으면 사람이 아니므로 조용히 버린다. */
  const from = request.headers.get('Origin') || '';
  if (from && from !== 'null') {
    let host = '';
    try { host = new URL(from).hostname; } catch (e) {}
    if (host !== new URL(request.url).hostname && !/(^|\.)sanlaw\.co\.kr$/.test(host)) return fail('홈페이지의 상담 신청서에서 다시 보내 주십시오.');
  }
  const auto = s(fd.get('감지된분야'), 60);
  if (auto && !/[가-힣]/.test(auto)) return reply(request, true, 200, '');

  const name = s(fd.get('성함') || fd.get('이름'), 40);
  const phone = s(fd.get('연락처'), 30);
  const email = s(fd.get('email'), 120);
  const msg = s(fd.get('상담내용'), 6000);
  const field = s(fd.get('감지된분야'), 60);
  const subj0 = s(fd.get('_subject'), 60) || '[홈페이지] 상담 문의';
  const consent = s(fd.get('개인정보동의'), 10);

  if (!name || !phone || !email || !msg) return fail('이름·연락처·이메일·상담 내용을 모두 적어 주십시오.');
  if (consent !== '동의함') return fail('개인정보 수집·이용에 동의하셔야 접수할 수 있습니다.');
  if (!/^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(email)) return fail('이메일 주소를 다시 확인해 주십시오.');
  if (!/^[0-9+\-()\s.]{7,30}$/.test(phone)) return fail('연락처를 다시 확인해 주십시오.');

  const files = fd.getAll('첨부파일').filter(f => f && typeof f === 'object' && f.size > 0);
  if (files.length > MAX_FILES) return fail(`첨부파일은 ${MAX_FILES}개까지 보낼 수 있습니다.`);
  let total = 0;
  for (const f of files) {
    if (!OK_EXT.test(f.name || '')) return fail('첨부파일은 PDF·그림(JPG·PNG)·워드 파일만 보낼 수 있습니다.');
    if (f.size > MAX_FILE) return fail('첨부파일은 1개당 10MB까지 보낼 수 있습니다.');
    total += f.size;
  }
  if (total > MAX_TOTAL) return fail('첨부파일 합계가 15MB를 넘습니다. 나누어 보내 주시거나 카카오톡으로 보내 주십시오.');

  /* ③ 의심스럽지만 사람일 수도 있는 글은 버리지 않고 제목 앞에 「[스팸 의심]」을 붙여 보낸다.
        외국인 의뢰인의 영문 문의는 띄어쓰기가 있고 중국어·일본어는 영문 글자가 아니므로 걸리지 않는다. */
  let odd = 0;
  const ms = s(fd.get('_ms'), 12);
  if (/^\d+$/.test(ms) && Number(ms) < 3000) odd += 2;                          // 화면을 연 지 3초 안에 보냄
  if (!/[가-힣]/.test(name) && /^[!-~]+$/.test(msg)) odd += 2;                      // 띄어쓰기 없는 영문·숫자 덩어리
  if ((msg.match(/https?:\/\//gi) || []).length >= 3) odd += 2;                  // 링크를 여러 개 붙인 광고
  if (!from) odd += 1;                                                           // 브라우저가 붙이는 출처 표시가 없음
  const flag = odd >= 2 ? '[스팸 의심] ' : '';

  const attachments = [];
  for (const f of files) {
    attachments.push({ content: b64(await f.arrayBuffer()), filename: s(f.name, 120) || 'file', type: f.type || 'application/octet-stream', disposition: 'attachment' });
  }

  const at = kst();
  const lines = [
    subj0, '',
    '접수 시각: ' + at + ' (한국 시각)',
    '성함: ' + name,
    '연락처: ' + phone,
    '이메일: ' + email,
    field ? '감지된 분야: ' + field : '',
    '개인정보 수집·이용 동의: 동의함', '',
    '── 상담 내용 ──', msg, '',
    files.length ? '첨부: ' + files.map(f => f.name).join(', ') : '첨부: 없음', '',
    '※ 회신은 위 이메일·연락처로 해 주십시오.',
    '※ 이 메일은 접수 30일 후 자동 삭제됩니다(★ 표시 또는 「보관」 라벨을 붙이면 남습니다).'
  ].filter((l, i, a) => l !== '' || a[i - 1] !== '');
  const text = lines.join('\n');
  const html = '<div style="font-family:sans-serif;font-size:14px;line-height:1.7;white-space:pre-wrap">' + esc(text) + '</div>';
  const subject = flag + subj0 + ' — ' + name;

  const body = { to: TO, from: FROM, subject, text, html, headers: { 'Reply-To': email } };
  if (attachments.length) body.attachments = attachments;

  const send = b => fetch((env.CF_EMAIL_API || API) + ACC + '/email/sending/send', {
    method: 'POST',
    headers: { Authorization: 'Bearer ' + TOKEN, 'Content-Type': 'application/json' },
    body: JSON.stringify(b)
  });

  let code = 'S0';
  try {
    let r = await send(body);
    if (!r.ok && r.status === 400) { delete body.headers; r = await send(body); }   // 회신 주소 머리글을 받지 않는 경우 다시 보냄
    let j = null; try { j = await r.json(); } catch (e) {}
    if (r.ok && (!j || j.success !== false)) {
      return reply(request, true, 200, '확인하는 대로 남겨 주신 연락처로 연락드리겠습니다.<br>남겨 주신 내용은 상담 안내에만 쓰고 30일 후 파기합니다.');
    }
    const e0 = j && j.errors && j.errors[0];
    code = (e0 && e0.code) || ('H' + r.status);
    console.log('send failed', r.status, j && JSON.stringify(j.errors || j).slice(0, 300));
  } catch (e) {
    code = 'NET';
    console.log('send error', String(e).slice(0, 200));
  }
  return reply(request, false, 502, '일시적인 문제로 전달되지 않았습니다. 번거로우시겠지만 전화나 카카오톡으로 연락해 주십시오.', code);
}

export function onRequest() {
  return new Response(null, { status: 303, headers: { Location: '/#contact' } });
}
