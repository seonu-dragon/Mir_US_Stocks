// 이 파일은 app.js 에서 기계적으로 분리된 코드다 (refactor/appjs-split-stage1).
// 커뮤니티 클러스터: 카드뉴스/SNS/게시판/투표/신고 (원본 app.js 14497-15814).
// index.html 에서 app.js 보다 먼저 로드되는 classic script. 최상위 function/let/const 는
// 전역 렉시컬 환경을 공유하므로 app.js 와 양방향 참조가 호출 시점에 해결된다.

// 저장소 접근은 storage.js 의 window.safeStorage 하나만 거친다(index.html 에서 이 파일보다
// 먼저 로드). 예전엔 여기에도 같은 7줄 폴백이 복사돼 있었다(WEBSITE_INSPECTION_REPORT §5-①).
// 혹시 빠졌을 때 파일 전체가 ReferenceError 로 죽지 않도록 무동작 스텁만 한 줄로 둔다.
if (!window.safeStorage) window.safeStorage = { get(_, f = null) { return f; }, set() { return false; }, remove() { return false; }, getJSON(_, f = null) { return f; }, setJSON() { return false; } };

const COMMUNITY_SNS_CHANNELS = [
  {
    id: "instagram",
    name: "Instagram",
    className: "sl-instagram",
    href: "https://www.instagram.com/seonu_dragon/",
    tag: "카드뉴스",
    desc: "매일 정리된 시장 카드뉴스와 핵심 차트를 이미지로 빠르게 확인할 수 있습니다.",
    cta: "인스타그램 보기",
  },
  {
    id: "x",
    name: "X (Twitter)",
    className: "sl-x",
    href: "https://x.com/dragon_seonu",
    tag: "장 전·후 요약",
    desc: "미국·국내 장 전·후 핵심 포인트를 짧게 정리해 올립니다. 실시간 시황 코멘트의 메인 채널입니다.",
    cta: "X 팔로우",
  },
  {
    id: "threads",
    name: "Threads",
    className: "sl-threads",
    href: "https://www.threads.com/@seonu_dragon",
    tag: "짧은 코멘트",
    desc: "시장 이슈에 대한 짧은 코멘트와 소식을 가볍게 받아볼 수 있습니다.",
    cta: "Threads 보기",
  },
  {
    id: "naver",
    name: "네이버 블로그",
    className: "sl-naver",
    href: "https://blog.naver.com/ted_inc",
    tag: "심층 분석",
    desc: "더 긴 호흡의 시장 분석, 데이터 해설, 투자 아이디어를 글로 깊게 읽을 수 있습니다.",
    cta: "블로그 방문",
  },
];

function getCardNewsSets() {
  const cn = data.cardNews || {};
  return {
    us: cn.us && Array.isArray(cn.us.images) && cn.us.images.length ? cn.us : null,
    kr: cn.kr && Array.isArray(cn.kr.images) && cn.kr.images.length ? cn.kr : null,
  };
}

function renderCommunityCardNews() {
  const block = byId("communityCardnewsBlock");
  const gallery = byId("communityCardnewsGallery");
  const titleEl = byId("communityCardnewsTitle");
  const switchEl = byId("communityCardnewsSwitch");
  if (!block || !gallery) return;

  const sets = getCardNewsSets();
  if (!sets.us && !sets.kr) {
    block.hidden = true;
    return;
  }
  block.hidden = false;
  if (!sets[communityCardnewsView]) communityCardnewsView = sets.us ? "us" : "kr";

  if (switchEl) {
    switchEl.querySelectorAll("[data-cn]").forEach((btn) => {
      const v = btn.dataset.cn;
      btn.disabled = !sets[v];
      btn.classList.toggle("is-active", v === communityCardnewsView && !!sets[v]);
      btn.onclick = () => {
        if (!sets[v] || v === communityCardnewsView) return;
        communityCardnewsView = v;
        renderCommunityCardNews();
      };
    });
  }

  const active = sets[communityCardnewsView];
  if (titleEl) {
    titleEl.textContent = active.title || (communityCardnewsView === "us" ? "미국 시장 카드뉴스" : "국내 시장 카드뉴스");
  }

  const cardHtml = (src, idx) => `
    <figure class="community-cardnews-card" data-idx="${idx}" role="button" tabindex="0" aria-label="카드뉴스 ${idx + 1} 크게 보기">
      <img src="${escapeHtml(src)}" alt="카드뉴스 ${idx + 1}" loading="lazy" decoding="async">
    </figure>
  `;
  const row3 = active.images.slice(0, 3);
  const row2 = active.images.slice(3);
  gallery.innerHTML = `
    <div class="community-cardnews-row community-cardnews-row-3">
      ${row3.map((src, idx) => cardHtml(src, idx)).join("")}
    </div>
    ${row2.length ? `
    <div class="community-cardnews-row community-cardnews-row-2">
      ${row2.map((src, idx) => cardHtml(src, idx + 3)).join("")}
    </div>
    ` : ""}
  `;

  gallery.querySelectorAll(".community-cardnews-card").forEach((card) => {
    const open = () => openLightbox(active.images, Number(card.dataset.idx) || 0);
    card.addEventListener("click", open);
    card.addEventListener("keydown", (event) => {
      if (event.key === "Enter" || event.key === " ") {
        event.preventDefault();
        open();
      }
    });
  });
}

function renderCommunityNews() {
  renderCommunityCardNews();
  const grid = byId("communitySnsGrid");
  if (!grid) return;
  grid.innerHTML = COMMUNITY_SNS_CHANNELS.map((ch) => `
    <article class="community-sns-card ${ch.className}">
      <div class="community-sns-head">
        <span class="community-sns-tag">${escapeHtml(ch.tag)}</span>
        <h3>${escapeHtml(ch.name)}</h3>
      </div>
      <p>${escapeHtml(ch.desc)}</p>
      <a class="community-sns-cta" href="${escapeHtml(ch.href)}" target="_blank" rel="noopener">${escapeHtml(ch.cta)} →</a>
    </article>
  `).join("");
}

function computeCommunityHotTopics(limit = 8) {
  const social = data.social_sentiment || {};
  const scores = new Map();
  const add = (ticker, weight, source) => {
    const t = String(ticker || "").toUpperCase();
    if (!t) return;
    const prev = scores.get(t) || { ticker: t, score: 0, sources: new Set() };
    prev.score += weight;
    prev.sources.add(source);
    scores.set(t, prev);
  };
  (social.reddit || []).forEach((item, idx) => add(item.ticker, Math.max(1, 12 - idx) + Math.min(6, (item.mentions || 0) / 200), "reddit"));
  (social.stocktwits || []).forEach((item, idx) => add(item.ticker, Math.max(1, 10 - idx), "stocktwits"));
  (social.yahoo || []).forEach((item, idx) => add(item.ticker, Math.max(1, 8 - idx), "yahoo"));
  return [...scores.values()]
    .sort((a, b) => b.score - a.score)
    .slice(0, limit);
}

function renderCommunityHotTopics() {
  const el = byId("communityHotTopics");
  if (!el) return;
  const topics = computeCommunityHotTopics();
  if (!topics.length) {
    el.innerHTML = `<p class="muted">소셜 트렌드 데이터가 아직 없습니다. AI 브리핑 파이프라인 실행 후 표시됩니다.</p>`;
    return;
  }
  el.innerHTML = `
    <div class="community-hot-head">
      <strong>지금 가장 뜨거운 종목</strong>
    </div>
    <div class="community-hot-grid">
      ${topics.map((topic, idx) => {
        const stock = stockByTicker(topic.ticker);
        const sources = [...topic.sources].map((s) => ({
          reddit: "Reddit",
          stocktwits: "Stocktwits",
          yahoo: "Yahoo",
        }[s] || s)).join(" · ");
        const change = stock ? stock.changePct : null;
        return `
          <button type="button" class="community-hot-card" data-ticker="${escapeHtml(topic.ticker)}">
            <div class="community-hot-top">
              <span class="community-hot-rank">#${idx + 1}</span>
              <span class="community-hot-ticker">${escapeHtml(stockLabel(topic.ticker))}</span>
              <span class="community-hot-change ${change == null ? "" : cls(change)}">${change == null ? "—" : fmtDailyPct(change)}</span>
            </div>
            <span class="community-hot-name" title="${escapeHtml(stock ? stockSubLabel(stock) : "")}">${escapeHtml(stock ? stockSubLabel(stock) : "—")}</span>
            <span class="community-hot-sources">${escapeHtml(sources)}</span>
          </button>
        `;
      }).join("")}
    </div>
  `;
  el.querySelectorAll(".community-hot-card").forEach((card) => {
    card.addEventListener("click", () => openSocialTicker(card.dataset.ticker));
  });
}

function renderCommunityTrending() {
  renderSocialSentimentTables({
    reddit: "communityRedditTable",
    stocktwits: "communityStocktwitsTable",
    yahoo: "communityYahooTable",
  });
  renderCommunityHotTopics();
}

const COMMUNITY_NICKNAME_KEY = "mir_community_nickname_v1";
const COMMUNITY_CLIENT_KEY = "mir_community_client_v1";
const COMMUNITY_POLL_MS = 12000;

let communityPostsCache = [];
let communityBoardError = "";
let communityPollTimer = null;
let communityFetchPromise = null;
let communityReplyPostId = null;
let communitySortMode = "latest";
const COMMUNITY_PAGE_SIZE = 10;
let communityBoardPage = 1;
const COMMUNITY_MINICHART_KEY = "mir_community_minichart_v1";
let communityShowMiniChart = window.safeStorage.get(COMMUNITY_MINICHART_KEY) !== "0";
// 새 글/댓글 배너용 — 마지막으로 본 글·댓글 id 집합(null이면 첫 로드 전).
let communitySeenPostIds = null;
let communitySeenCommentIds = null;
let communityNewCount = 0;
const COMMUNITY_HIDDEN_KEY = "mir_community_hidden_v1";
const COMMUNITY_ADMIN_KEY_LS = "mir_community_admin_key_v1";
let communityVotePeriod = "day";
// 댓글 등록 중인 글 id — 버튼과 Ctrl/⌘+Enter 가 공유하는 중복 전송 가드.
const communityCommentInFlight = new Set();

// ----- 낙관적 반영(WEBSITE_INSPECTION_REPORT §4-③) -----
// COMMUNITY_DO 가 없는 KV 폴백 환경에선 글·댓글·좋아요가 서버에서 201 로 받아들여져도
// 곧바로 목록을 다시 읽으면 엣지 동기화 지연(최종 일관성)으로 직전 상태가 올 수 있다.
// 그래서 (1) 서버가 돌려준 항목을 로컬 목록에 즉시 병합해 그리고, (2) 그 항목을
// 오버레이에 TTL 과 함께 적어 두었다가 이후 poll 응답에 아직 없으면 다시 얹는다.
// 서버 목록에 나타나면(수렴) 오버레이에서 지운다. 모든 병합은 id 로 dedupe 하므로
// poll 이 몇 번을 돌아도 같은 글이 두 번 들어가지 않는다.
const COMMUNITY_OVERLAY_TTL_MS = 90000;
const communityOverlay = { posts: new Map(), comments: new Map(), likes: new Map() };

// 서버 create 응답의 post/comment 는 원본(clientId 포함)이다 → 목록 응답과 같은 공개 모양으로.
function communityPublicPost(post) {
  const { clientId, likes, reports, ...rest } = post || {};
  return { ...rest, mine: true, likeCount: 0, liked: false, comments: [] };
}

function communityPublicComment(comment) {
  const { clientId, reports, ...rest } = comment || {};
  return { ...rest, mine: true };
}

function communityPruneOverlay(now = Date.now()) {
  for (const map of [communityOverlay.posts, communityOverlay.likes]) {
    for (const [k, v] of map) if (v.until <= now) map.delete(k);
  }
  for (const [postId, byCid] of communityOverlay.comments) {
    for (const [k, v] of byCid) if (v.until <= now) byCid.delete(k);
    if (!byCid.size) communityOverlay.comments.delete(postId);
  }
}

// 서버 목록 위에 오버레이를 얹는다(멱등). 서버가 이미 반영한 항목은 오버레이에서 지운다.
function communityApplyOverlay(serverPosts) {
  communityPruneOverlay();
  const posts = (Array.isArray(serverPosts) ? serverPosts : [])
    .map((p) => ({ ...p, comments: Array.isArray(p.comments) ? [...p.comments] : [] }));
  const byId = new Map(posts.map((p) => [p.id, p]));
  for (const [id, entry] of communityOverlay.posts) {
    if (byId.has(id)) { communityOverlay.posts.delete(id); continue; }
    posts.unshift(entry.post);
    byId.set(id, entry.post);
  }
  for (const [postId, byCid] of communityOverlay.comments) {
    const post = byId.get(postId);
    if (!post) continue;
    const have = new Set(post.comments.map((c) => c.id));
    for (const [cid, entry] of byCid) {
      if (have.has(cid)) { byCid.delete(cid); continue; }
      post.comments.push(entry.comment);
    }
    if (!byCid.size) communityOverlay.comments.delete(postId);
  }
  for (const [postId, entry] of communityOverlay.likes) {
    const post = byId.get(postId);
    if (!post) continue;
    if (post.liked === entry.liked && communityLikeCount(post) === entry.likeCount) {
      communityOverlay.likes.delete(postId);
      continue;
    }
    post.liked = entry.liked;
    post.likeCount = entry.likeCount;
    delete post.likes;
  }
  return posts;
}

function communityMergePost(post) {
  if (!post || !post.id) return;
  const pub = communityPublicPost(post);
  communityOverlay.posts.set(pub.id, { post: pub, until: Date.now() + COMMUNITY_OVERLAY_TTL_MS });
  if (!communityPostsCache.some((p) => p.id === pub.id)) communityPostsCache = [pub, ...communityPostsCache];
  if (communitySeenPostIds) communitySeenPostIds.add(pub.id); // 내 글이 "새 소식" 배너로 잡히지 않게
}

function communityMergeComment(postId, comment) {
  if (!postId || !comment || !comment.id) return;
  const pub = communityPublicComment(comment);
  let byCid = communityOverlay.comments.get(postId);
  if (!byCid) { byCid = new Map(); communityOverlay.comments.set(postId, byCid); }
  byCid.set(pub.id, { comment: pub, until: Date.now() + COMMUNITY_OVERLAY_TTL_MS });
  const post = communityPostsCache.find((p) => p.id === postId);
  if (post) {
    const list = Array.isArray(post.comments) ? post.comments : [];
    if (!list.some((c) => c.id === pub.id)) post.comments = [...list, pub];
  }
  if (communitySeenCommentIds) communitySeenCommentIds.add(pub.id);
}

function communityMergeLike(postId, likeCount, liked) {
  if (!postId || typeof likeCount !== "number") return;
  communityOverlay.likes.set(postId, { likeCount, liked: liked === true, until: Date.now() + COMMUNITY_OVERLAY_TTL_MS });
  const post = communityPostsCache.find((p) => p.id === postId);
  if (post) {
    post.likeCount = likeCount;
    post.liked = liked === true;
    delete post.likes;
  }
}

function getCommunityHiddenIds() {
  const arr = window.safeStorage.getJSON(COMMUNITY_HIDDEN_KEY, []);
  return new Set(Array.isArray(arr) ? arr : []);
}

function addCommunityHiddenId(id) {
  const set = getCommunityHiddenIds();
  set.add(id);
  window.safeStorage.setJSON(COMMUNITY_HIDDEN_KEY, [...set]);
}

function clearCommunityHiddenIds() {
  window.safeStorage.remove(COMMUNITY_HIDDEN_KEY);
}

function getCommunityAdminKey() {
  return window.safeStorage.get(COMMUNITY_ADMIN_KEY_LS, "") || "";
}

function setCommunityAdminKey(key) {
  if (key) window.safeStorage.set(COMMUNITY_ADMIN_KEY_LS, String(key));
}

// 관리자 요청 공통 헤더. 키는 URL 이 아니라 헤더로만 보낸다(쿼리스트링은 프록시·브라우저
// 이력·접근로그에 남는다). 워커(yahoo-proxy.js:194-201)는 X-Admin-Key 를 정식으로 받고,
// 쿼리/본문 adminKey 는 워커 쪽 구형 폴백일 뿐이라 클라이언트에서는 더 이상 쓰지 않는다.
function communityAdminHeaders(extra) {
  const headers = { "Content-Type": "application/json", ...(extra || {}) };
  const key = getCommunityAdminKey();
  if (key) headers["X-Admin-Key"] = key;
  return headers;
}

function isCommunityAdmin() {
  return Boolean(getCommunityAdminKey());
}

// 워커가 주는 에러 코드는 영어 식별자다(forbidden_origin, content_too_short …).
// 그대로 토스트에 띄우면 사용자는 무슨 뜻인지 알 수 없다 — 한국어 문구로 옮긴다.
// ai-mode.js 의 aiWorkerErrorMessage 와 같은 표를 쓴다(전역 이름 충돌 방지를 위해
// 표만 공유하고 래퍼는 파일별로 둔다).
const MIR_WORKER_ERROR_KO = {
  forbidden_origin: "이 주소에서는 AI·커뮤니티 기능을 쓸 수 없습니다(허용되지 않은 출처).",
  forbidden: "권한이 없습니다. 관리자 키를 확인해 주세요.",
  no_user_message: "보낼 내용이 비어 있습니다.",
  content_too_short: "내용을 2자 이상 입력해 주세요.",
  content_too_long: "내용이 너무 깁니다. 줄여서 다시 시도해 주세요.",
  missing_client_id: "브라우저 식별자를 만들지 못했습니다. 새로고침 후 다시 시도해 주세요.",
  bad_json: "요청 형식이 올바르지 않습니다. 새로고침 후 다시 시도해 주세요.",
  not_found: "대상을 찾을 수 없습니다. 이미 삭제되었을 수 있습니다.",
  rate_limited: "요청이 너무 잦습니다. 잠시 후 다시 시도해 주세요.",
  no_community_kv: "게시판을 일시적으로 사용할 수 없습니다.",
  community_do_unavailable: "게시판을 일시적으로 사용할 수 없습니다.",
  already_voted: "오늘은 이미 투표했습니다.",
  turnstile_required: "보안 확인이 필요합니다. 다시 시도해 주세요.",
  turnstile_failed: "보안 확인에 실패했습니다. 다시 시도해 주세요.",
  turnstile_unavailable: "보안 확인 서버에 연결하지 못했습니다. 잠시 후 다시 시도해 주세요.",
};

// ===== Cloudflare Turnstile(봇 방지, 2026-10-21) =====
// market_config.js 의 window.MIR_CLOUDFLARE.turnstileSiteKey 가 **비어 있으면 아무것도 안 한다** —
// 스크립트를 받지 않고, 요청 본문도 예전과 글자 하나 다르지 않다. 키가 있으면:
//   · 쓰기 폼(글 본문·댓글·투표 종목 입력)에 처음 포커스가 갈 때 위젯 스크립트를 지연 로드하고,
//   · 글·댓글·투표를 보낼 때마다 새 토큰을 하나 받아 본문 turnstileToken 으로 싣는다(토큰은 1회용).
// 위젯은 interaction-only 라 평소엔 보이지 않고, Cloudflare 가 사람 확인이 필요하다고 볼 때만
// 화면 아래에 잠깐 뜬다.
const MIR_TURNSTILE_SRC = "https://challenges.cloudflare.com/turnstile/v0/api.js?render=explicit";
const MIR_TURNSTILE_TIMEOUT_MS = 60000;
let mirTurnstileScriptPromise = null;

function mirTurnstileSiteKey() {
  const cfg = window.MIR_CLOUDFLARE;
  const key = cfg && typeof cfg.turnstileSiteKey === "string" ? cfg.turnstileSiteKey.trim() : "";
  return key;
}

function mirTurnstileLoad() {
  if (window.turnstile && typeof window.turnstile.render === "function") return Promise.resolve(window.turnstile);
  if (mirTurnstileScriptPromise) return mirTurnstileScriptPromise;
  mirTurnstileScriptPromise = new Promise((resolve, reject) => {
    const s = document.createElement("script");
    s.src = MIR_TURNSTILE_SRC;
    s.async = true;
    s.onload = () => (window.turnstile ? resolve(window.turnstile) : reject(new Error("turnstile_load")));
    s.onerror = () => reject(new Error("turnstile_load"));
    document.head.appendChild(s);
  }).catch((err) => {
    mirTurnstileScriptPromise = null; // 다음 시도에서 다시 받는다
    throw err;
  });
  return mirTurnstileScriptPromise;
}

// 쓰기 폼을 열 때 부른다. 키가 없으면 아무 요청도 하지 않는다.
function mirTurnstilePreload() {
  if (!mirTurnstileSiteKey()) return;
  mirTurnstileLoad().catch(() => {});
}

// 키가 없으면 "" (토큰 없이 보낸다 = 기존 동작). 키가 있으면 새 토큰을 받거나 실패 시 throw.
async function mirTurnstileToken(action = "community") {
  const sitekey = mirTurnstileSiteKey();
  if (!sitekey) return "";
  let ts;
  try {
    ts = await mirTurnstileLoad();
  } catch (_) {
    throw new Error("보안 확인을 불러오지 못했습니다. 잠시 후 다시 시도해 주세요.");
  }
  let host = document.getElementById("mirTurnstileHost");
  if (!host) {
    host = document.createElement("div");
    host.id = "mirTurnstileHost";
    host.style.cssText = "position:fixed;left:50%;bottom:16px;transform:translateX(-50%);z-index:2147483000;";
    document.body.appendChild(host);
  }
  // AI 확인 상자는 한가운데 카드로 띄운다. 화면 맨 아래에 안내 없이 뜨면 채팅창을 보던 사람이 놓친다(2026-12-29).
  const card = document.createElement("div");
  const slot = document.createElement("div");
  card.appendChild(slot);
  host.appendChild(card);
  return new Promise((resolve, reject) => {
    let widgetId = null;
    let settled = false;
    let asked = false;
    let lastCode = "";
    const finish = (err, token) => {
      if (settled) return;
      settled = true;
      clearTimeout(timer);
      try { if (widgetId != null) ts.remove(widgetId); } catch (_) { /* 이미 제거됨 */ }
      card.remove();
      host.style.transform = "translateX(-50%)";
      if (err) reject(err); else resolve(token);
    };
    const fail = () => {
      const err = new Error(MIR_WORKER_ERROR_KO.turnstile_failed);
      if (lastCode) err.userMessage = `보안 확인을 완료하지 못했습니다(코드 ${lastCode}). 새로고침 후 다시 시도해 주세요.`;
      else if (asked) err.userMessage = "보안 확인 시간이 지났습니다. 다시 질문한 뒤 '사람인지 확인' 상자를 눌러 주세요.";
      finish(err);
    };
    let timer = setTimeout(fail, MIR_TURNSTILE_TIMEOUT_MS);
    // 위젯은 일시 오류를 스스로 다시 시도한다. 설정 오류(110·400 번대)만 바로 끝내고 나머지는 시간 초과까지 기다린다.
    const onError = (code) => {
      lastCode = String(code || "");
      if (!lastCode || /^(110|400)/.test(lastCode)) fail();
      return true;
    };
    const onAsk = () => {
      if (settled || asked) return;
      asked = true;
      clearTimeout(timer);
      timer = setTimeout(fail, MIR_TURNSTILE_TIMEOUT_MS * 2);
      if (action !== "ai") return;
      card.style.cssText = "position:fixed;left:50%;top:50%;transform:translate(-50%,-50%);padding:20px;border-radius:12px;background:#1c1d22;color:#fff;box-shadow:0 0 0 100vmax rgba(0,0,0,.55);text-align:center;font-size:15px;";
      const note = document.createElement("p");
      note.textContent = "AI 답변을 받으려면 아래 상자를 눌러 주세요.";
      note.style.cssText = "margin:0 0 12px;";
      card.insertBefore(note, slot);
      host.style.transform = "none"; // transform 이 있으면 안쪽 fixed 가 host 기준이 된다
    };
    try {
      widgetId = ts.render(slot, {
        sitekey,
        action,
        appearance: "interaction-only",
        callback: (token) => finish(null, String(token || "")),
        "before-interactive-callback": onAsk,
        "error-callback": onError,
        "expired-callback": fail,
        "timeout-callback": fail,
      });
    } catch (_) {
      fail();
    }
  });
}

// 요청 본문에 토큰을 붙인다. 키가 없으면 body 를 그대로 돌려준다(필드 추가 없음).
// 토큰을 못 받으면(잘못된 사이트 키·위젯 차단·시간 초과) 막지 않고 토큰 없이 보낸다 — 판단은 워커가 한다.
// 워커에 TURNSTILE_SECRET 이 없으면 그대로 통과, 있으면 403 turnstile_required 로 한국어 문구가 뜬다.
// 예전엔 여기서 예외가 나 글쓰기 자체가 막혔다(2026-10-21 잘못된 사이트 키 400020 으로 확인).
async function mirWithTurnstile(body) {
  let token = null;
  try {
    token = await mirTurnstileToken();
  } catch (e) {
    token = null;
  }
  return token ? { ...body, turnstileToken: token } : body;
}

// ===== AI 사람 확인 통과증(2026-12-29) =====
// 워커의 AI 경로(/chat·/formula)를 부를 때 fetch 대신 쓴다. 워커가 403 ai_pass_required 로 답할 때만
// Turnstile 토큰을 받아 /ai-pass 에서 1시간짜리 통과증으로 바꾸고, 같은 요청을 한 번 더 보낸다.
// 그 밖의 응답은 fetch 와 똑같다(옛 워커·시크릿 없는 워커에서는 통과증을 요구하지 않는다).
const MIR_AI_PASS_KEY = "mirAiPass:v1";
let mirAiPassPromise = null;

function mirAiPassRead() {
  try {
    const v = JSON.parse(sessionStorage.getItem(MIR_AI_PASS_KEY) || "null");
    return v && typeof v.pass === "string" && Number(v.expiresAt) > Date.now() + 5000 ? v.pass : "";
  } catch (_) { return ""; }
}

function mirAiPassFetch(url) {
  if (mirAiPassPromise) return mirAiPassPromise;
  mirAiPassPromise = (async () => {
    const turnstileToken = await mirTurnstileToken("ai");
    const res = await fetch(new URL("/ai-pass", url).href, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ turnstileToken }),
    });
    const data = await res.json();
    if (!res.ok || !data || !data.pass) {
      const err = new Error("ai_pass");
      err.userMessage = data && typeof data.message === "string" ? data.message : "";
      throw err;
    }
    try { sessionStorage.setItem(MIR_AI_PASS_KEY, JSON.stringify(data)); } catch (_) { /* 저장 못 해도 이번엔 쓴다 */ }
    return data.pass;
  })().finally(() => { mirAiPassPromise = null; });
  return mirAiPassPromise;
}

async function mirAiFetch(url, body, signal) {
  const send = (pass) => fetch(url, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(pass ? { ...body, aiPass: pass } : body),
    signal,
  });
  const res = await send(mirAiPassRead());
  if (res.status !== 403) return res;
  let code = "";
  try { code = String((await res.clone().json()).error || ""); } catch (_) { code = ""; }
  if (code !== "ai_pass_required") return res;
  try { sessionStorage.removeItem(MIR_AI_PASS_KEY); } catch (_) { /* 저장소 없음 */ }
  let pass = "";
  try {
    pass = await mirAiPassFetch(url);
  } catch (err) {
    // 어느 단계에서 막혔는지 보여 준다. 예전엔 모두 "새로고침 후 다시 시도" 한 문구라 원인을 알 수 없었다.
    const message = (err && err.userMessage) || (err && /[가-힣]/.test(err.message) ? err.message : "");
    return message ? mirAiDenied(message) : res;
  }
  const retried = await send(pass);
  if (retried.status !== 403) return retried;
  try { code = String((await retried.clone().json()).error || ""); } catch (_) { code = ""; }
  return code === "ai_pass_required"
    ? mirAiDenied("확인은 됐지만 접속 주소가 바뀌어 연결하지 못했습니다. VPN·비공개 릴레이를 끄고 다시 시도해 주세요.")
    : retried;
}

function mirAiDenied(message) {
  return new Response(JSON.stringify({ error: "ai_pass_failed", message }), {
    status: 403,
    headers: { "Content-Type": "application/json" },
  });
}

// status 도 함께 본다 — 코드가 없는 5xx/네트워크 실패에도 한국어 문구를 준다.
function mirWorkerErrorKo(data, status, fallback) {
  const code = String((data && (data.error || data.code)) || "").trim();
  if (code && MIR_WORKER_ERROR_KO[code]) return MIR_WORKER_ERROR_KO[code];
  const num = Number(status) || 0;
  if (num === 429) return MIR_WORKER_ERROR_KO.rate_limited;
  if (num === 403) return MIR_WORKER_ERROR_KO.forbidden;
  if (num === 404) return MIR_WORKER_ERROR_KO.not_found;
  if (num >= 500) return "서버에 일시적인 문제가 있습니다. 잠시 후 다시 시도해 주세요.";
  if (num === 0) return "네트워크에 연결하지 못했습니다. 연결 상태를 확인해 주세요.";
  // 워커가 사람이 읽을 한국어 message 를 주면 그대로(코드보다 우선순위는 낮다).
  const msg = data && typeof data.message === "string" ? data.message.trim() : "";
  if (msg && !/^[a-z0-9_]+$/.test(msg)) return msg;
  return fallback || "요청을 처리하지 못했습니다.";
}

function communityErrorMessage(data, status, fallback) {
  return mirWorkerErrorKo(data, status, fallback);
}

function getCommunityNickname() {
  return String(window.safeStorage.get(COMMUNITY_NICKNAME_KEY, "") || "").trim();
}

function setCommunityNickname(name) {
  window.safeStorage.set(COMMUNITY_NICKNAME_KEY, String(name || "").trim().slice(0, 20));
}

// 저장소가 막힌 브라우저에서는 세션 동안만 유지되는 임시 id 를 쓴다(매 호출마다 새 id 를
// 만들면 본인 글 삭제·좋아요 판정이 전부 어긋난다).
let _communityEphemeralClientId = "";
function getCommunityClientId() {
  let id = window.safeStorage.get(COMMUNITY_CLIENT_KEY, "") || _communityEphemeralClientId;
  if (!id) {
    id = `c-${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 10)}`;
    if (!window.safeStorage.set(COMMUNITY_CLIENT_KEY, id)) _communityEphemeralClientId = id;
  }
  return id;
}

function communityApiUrl(path = "") {
  if (!LIVE_DATA_PROXY) return "";
  const base = LIVE_DATA_PROXY.replace(/\/$/, "");
  return `${base}${path}`;
}

function startCommunityPolling() {
  stopCommunityPolling();
  if (!LIVE_DATA_PROXY) return;
  communityPollTimer = setInterval(() => {
    if (currentTab === "community" && communitySubTab === "board") {
      fetchCommunityPosts({ silent: true });
    }
  }, COMMUNITY_POLL_MS);
}

function stopCommunityPolling() {
  if (communityPollTimer) {
    clearInterval(communityPollTimer);
    communityPollTimer = null;
  }
}

// requireKnown(기본): 스냅샷에 없는 티커는 빈 문자열. 예전엔 "ZZZZ" 같은 입력을 그대로
// 흘려 존재하지 않는 종목에 투표·글 태그가 붙었다. 목록 필터는 반대 시장 종목(국내 모드의
// AAPL 등)으로도 걸러야 해서 requireKnown:false 로 관대하게 쓴다.
function resolveCommunityTickerInput(raw, { requireKnown = true } = {}) {
  const text = String(raw || "").trim();
  if (!text) return "";
  const direct = text.toUpperCase().replace(/[^A-Z0-9.\-]/g, "");
  if (direct && stockByTicker(direct)) return direct;
  const resolved = typeof resolveTickerQuery === "function" ? resolveTickerQuery(text) : "";
  if (resolved && stockByTicker(resolved)) return resolved;
  return requireKnown ? "" : (resolved || direct);
}

function formatCommunityTime(iso) {
  try {
    const d = new Date(iso);
    if (Number.isNaN(d.getTime())) return "";
    return d.toLocaleString("ko-KR", { month: "short", day: "numeric", hour: "2-digit", minute: "2-digit" });
  } catch {
    return "";
  }
}

// 서버는 더 이상 clientId(=삭제 권한의 근거)나 좋아요 누른 사람 목록을 내려주지
// 않는다. 요청자 기준으로 계산된 mine/liked/likeCount 만 온다.
// `?? ` 폴백은 아직 옛 워커가 떠 있는 동안 UI 가 죽지 않게 하는 임시 경로다 —
// 워커를 재배포하면 응답에 likes/clientId 자체가 없어 자연히 새 경로만 탄다.
function communityLikeCount(post) {
  if (post && typeof post.likeCount === "number") return post.likeCount;
  return Array.isArray(post && post.likes) ? post.likes.length : 0;
}

function communityLikedByMe(post) {
  if (post && typeof post.liked === "boolean") return post.liked;
  return Array.isArray(post && post.likes) && post.likes.includes(getCommunityClientId());
}

// 이 글/댓글이 내 것인가. 서버 판정(mine)을 우선한다.
function communityIsMine(item) {
  if (item && typeof item.mine === "boolean") return item.mine;
  return Boolean(item) && item.clientId === getCommunityClientId();
}

function communityCommentCount(post) {
  return Array.isArray(post && post.comments) ? post.comments.length : 0;
}

function communityTimeVal(post) {
  const t = Date.parse(post && post.createdAt);
  return Number.isFinite(t) ? t : 0;
}

// 게시판에 등장한 작성자 닉네임 목록(긴 이름 우선 — 부분 일치 충돌 방지).
function communityKnownAuthors() {
  const names = new Set();
  communityPostsCache.forEach((p) => {
    if (p && p.author) names.add(p.author);
    (Array.isArray(p && p.comments) ? p.comments : []).forEach((c) => {
      if (c && c.author) names.add(c.author);
    });
  });
  return [...names].filter(Boolean).sort((a, b) => b.length - a.length);
}

// 본문·댓글의 @닉네임 멘션을 강조 span으로 변환한다(이미 escapeHtml 된 문자열에 적용).
// 닉네임에 공백이 있을 수 있어(예: "젠슨 황") 실제 참여자 이름만 1패스로 매칭한다.
// 정규식은 렌더 1회당 한 번만 만든다 — 예전엔 글·댓글마다 전체 캐시를 다시 훑어
// 이름 목록과 RegExp 를 새로 만들었다(글 10개 × 댓글 n개 = O(n²)).
function communityMentionRegex() {
  const names = communityKnownAuthors();
  if (!names.length) return null;
  const pattern = names
    .map((n) => escapeHtml(n).replace(/[.*+?^${}()|[\]\\]/g, "\\$&"))
    .join("|");
  return new RegExp(`@(${pattern})`, "g");
}

function highlightCommunityMentions(escaped, re) {
  const text = String(escaped);
  const rx = re === undefined ? communityMentionRegex() : re;
  if (!rx || text.indexOf("@") < 0) return text;
  rx.lastIndex = 0;
  return text.replace(rx, (m, name) => `<span class="community-mention">@${name}</span>`);
}

// 종목 글 하단 미니 스파크라인(스냅샷 closeSeries 사용, 비동기 없음).
function communityMiniChartHtml(ticker) {
  if (!communityShowMiniChart) return "";
  const stock = ticker ? stockByTicker(ticker) : null;
  const series = stock && Array.isArray(stock.closeSeries) ? stock.closeSeries : null;
  if (!series || series.length < 2) return "";
  const color = (stock.changePct ?? 0) >= 0 ? "var(--pos)" : "var(--neg)";
  return `<div class="community-post-spark">${sparklineSvg(series, { width: 160, height: 40, color })}</div>`;
}

// 닉네임 기반 일관 색상 아바타(로그인 없는 익명 작성자 시각 구분).
function communityAvatarColor(name) {
  const str = String(name || "익명");
  let hash = 0;
  for (let i = 0; i < str.length; i++) hash = (hash * 31 + str.charCodeAt(i)) >>> 0;
  // 흰 글자 이니셜이 어느 색상에서도 4.5:1 이상이 되도록 명도를 낮게(45% 는 노랑·연두에서 2.5:1).
  return `hsl(${hash % 360}, 55%, 30%)`;
}

function communityAvatarHtml(name) {
  const label = String(name || "익명").trim();
  const initial = label ? Array.from(label)[0].toUpperCase() : "?";
  return `<span class="community-avatar" style="background:${communityAvatarColor(label)}" aria-hidden="true">${escapeHtml(initial)}</span>`;
}

// ----- 신고: 신고자 본인 화면에서만 가림 + 관리자에게 신고 로그 전송 -----
async function reportCommunityPost(postId) {
  if (!postId) return;
  const reason = await showAppPrompt(
    "신고 사유를 적어주세요(선택). 신고한 글은 내 화면에서 가려지고, 관리자가 검토합니다.",
    "",
    { title: "글 신고", okLabel: "신고" },
  );
  if (reason === null) return; // 취소
  addCommunityHiddenId(postId);
  renderCommunityBoard();
  const url = communityApiUrl("/community/report");
  if (!url) return;
  try {
    const res = await fetch(url, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ postId, clientId: getCommunityClientId(), reason: String(reason || "").slice(0, 200) }),
    });
    // 실패를 삼키면 사용자는 관리자에게 접수된 줄 안다(로컬 가림만 됐을 뿐).
    if (!res.ok) {
      let data = null;
      try { data = await res.json(); } catch (_) { data = null; }
      showAppToast(`${communityErrorMessage(data, res.status, "신고 접수에 실패했습니다.")} 글은 내 화면에서만 가려집니다.`, 3600);
      return;
    }
    showAppToast("신고를 접수했습니다. 이 글은 내 화면에서 가려집니다.");
  } catch (_) {
    showAppToast("신고를 전송하지 못했습니다(네트워크). 글은 내 화면에서만 가려집니다.", 3600);
  }
}

// ===== 투표 페이지 (하루 1표 · 일/주/월 순위) =====
let communityVoteSelectedChoice = null;
let communityVoteMyToday = null;
// 마지막으로 받은 순위(낙관적 반영의 바탕)와, 방금 던진 내 표(서버가 아직 안 보여주면 TTL 동안 얹는다).
let communityVoteRankingCache = null;
let communityVoteLocal = null;

// 서버 순위 위에 내 표를 얹는다: 오늘 이미 던진 표(prev)가 있었으면 그 칸을 빼고 새 표를 더한다.
// (하루 1표 교체 규칙이라 일/주/월 어느 기간에도 오늘 표는 포함된다.)
function communityApplyVoteLocal(rank) {
  if (!communityVoteLocal || communityVoteLocal.until <= Date.now()) { communityVoteLocal = null; return rank; }
  const rows = new Map();
  for (const row of [...(rank.buyRanking || []), ...(rank.sellRanking || [])]) {
    if (!rows.has(row.ticker)) rows.set(row.ticker, { ticker: row.ticker, total: row.total || 0, buy: row.buy || 0, sell: row.sell || 0 });
  }
  const bump = (v, delta) => {
    if (!v || !v.ticker || !COMMUNITY_VOTE_META[v.choice]) return;
    if (!rows.has(v.ticker)) rows.set(v.ticker, { ticker: v.ticker, total: 0, buy: 0, sell: 0 });
    const row = rows.get(v.ticker);
    row.total = Math.max(0, row.total + delta);
    row[v.choice] = Math.max(0, row[v.choice] + delta);
  };
  bump(communityVoteLocal.prev, -1);
  bump(communityVoteLocal.vote, +1);
  const all = [...rows.values()];
  return {
    buyRanking: all.filter((r) => r.buy > 0).sort((a, b) => b.buy - a.buy || b.total - a.total).slice(0, 20),
    sellRanking: all.filter((r) => r.sell > 0).sort((a, b) => b.sell - a.sell || b.total - a.total).slice(0, 20),
    totalVotes: Math.max(0, (rank.totalVotes || 0) + (communityVoteLocal.prev ? 0 : 1)),
  };
}

function renderCommunityVoteMine() {
  const mine = byId("communityVoteMine");
  if (!mine) return;
  mine.textContent = communityVoteMyToday
    ? `오늘 내 투표: ${stockLabel(communityVoteMyToday.ticker)} · ${COMMUNITY_VOTE_META[communityVoteMyToday.choice]?.label || communityVoteMyToday.choice} (다시 투표하면 교체됩니다)`
    : "오늘은 아직 투표하지 않았습니다.";
}

const COMMUNITY_VOTE_META = {
  buy: { label: "매수", color: "var(--pos)" },
  sell: { label: "매도", color: "var(--neg)" },
};

function renderCommunityVote({ optimistic = false } = {}) {
  const choicesBox = byId("communityVoteChoices");
  if (choicesBox) {
    choicesBox.querySelectorAll(".community-vote-choice").forEach((btn) => {
      btn.classList.toggle("is-selected", btn.dataset.choice === communityVoteSelectedChoice);
    });
  }
  byId("communityVoteRankTabs")?.querySelectorAll(".community-rank-tab").forEach((btn) => {
    btn.classList.toggle("is-active", btn.dataset.period === communityVotePeriod);
  });
  renderCommunityVoteMine();
  if (optimistic && communityVoteRankingCache) {
    // 방금 던진 표를 직전 순위 위에 얹어 즉시 그리고, 서버 확인은 조용히 뒤따른다.
    const shown = communityApplyVoteLocal(communityVoteRankingCache);
    renderCommunityVoteRanking(shown.buyRanking, shown.sellRanking, shown.totalVotes);
    fetchCommunityVotes({ silent: true });
    return;
  }
  fetchCommunityVotes();
}

async function fetchCommunityVotes({ silent = false } = {}) {
  const box = byId("communityVoteRanking");
  if (!box) return;
  const url = communityApiUrl(`/community/votes?period=${encodeURIComponent(communityVotePeriod)}&clientId=${encodeURIComponent(getCommunityClientId())}`);
  if (!url) { box.innerHTML = `<div class="community-empty">투표 기능을 사용할 수 없습니다.</div>`; return; }
  if (!silent) box.innerHTML = `<div class="community-empty">순위를 불러오는 중…</div>`;
  try {
    const res = await fetch(url, { cache: "no-store" });
    const data = await res.json();
    if (!res.ok) throw new Error(data.error || "load_failed");
    communityVoteRankingCache = { buyRanking: data.buyRanking || [], sellRanking: data.sellRanking || [], totalVotes: data.totalVotes || 0 };
    const serverMine = data.myToday || null;
    const local = communityVoteLocal && communityVoteLocal.until > Date.now() ? communityVoteLocal : null;
    if (local && serverMine && serverMine.ticker === local.vote.ticker && serverMine.choice === local.vote.choice) {
      communityVoteLocal = null; // 서버가 내 표를 반영했다(수렴)
    }
    // KV 지연으로 서버가 아직 직전 상태를 주면 TTL 동안은 내 표를 유지한다.
    communityVoteMyToday = communityVoteLocal ? communityVoteLocal.vote : serverMine;
    renderCommunityVoteMine();
    const shown = communityApplyVoteLocal(communityVoteRankingCache);
    renderCommunityVoteRanking(shown.buyRanking, shown.sellRanking, shown.totalVotes);
  } catch (err) {
    if (!silent) box.innerHTML = `<div class="community-empty">순위를 불러오지 못했습니다.</div>`;
  }
}

function communityVoteRankColHtml(rows, kind) {
  const meta = COMMUNITY_VOTE_META[kind];
  if (!rows.length) {
    return `
      <div class="community-vote-rank-col">
        <h3 class="community-vote-rank-title community-vote-${kind}">${meta.label} 순위</h3>
        <div class="community-empty">아직 ${meta.label} 투표가 없습니다.</div>
      </div>`;
  }
  return `
    <div class="community-vote-rank-col">
      <h3 class="community-vote-rank-title community-vote-${kind}">${meta.label} 순위</h3>
      <div class="community-vote-rank-list">
        ${rows.map((row, i) => {
          const stock = stockByTicker(row.ticker);
          const count = kind === "buy" ? row.buy : row.sell;
          return `
            <div class="community-vote-rank-row">
              <span class="community-vote-rank-num">${i + 1}</span>
              <button type="button" class="ticker-pill community-vote-rank-ticker" data-ticker="${escapeHtml(row.ticker)}">${escapeHtml(stockLabel(row.ticker))}</button>
              <span class="community-vote-rank-company muted">${stock ? escapeHtml(stock.company) : ""}</span>
              <span class="community-vote-rank-count community-vote-${kind}">${count}표</span>
              <span class="community-vote-rank-sub muted">전체 ${row.total}</span>
            </div>`;
        }).join("")}
      </div>
    </div>`;
}

function renderCommunityVoteRanking(buyRanking, sellRanking, totalVotes) {
  const box = byId("communityVoteRanking");
  if (!box) return;
  const periodLabel = communityVotePeriod === "month" ? "월간" : communityVotePeriod === "week" ? "주간" : "일간";
  if (!buyRanking.length && !sellRanking.length) {
    box.innerHTML = `<div class="community-empty">${periodLabel} 투표가 아직 없습니다. 첫 투표를 남겨보세요.</div>`;
    return;
  }
  box.innerHTML = `
    <p class="muted community-vote-rank-meta">${periodLabel} 총 ${totalVotes}표</p>
    <div class="community-vote-rank-cols">
      ${communityVoteRankColHtml(buyRanking, "buy")}
      ${communityVoteRankColHtml(sellRanking, "sell")}
    </div>
  `;
  box.querySelectorAll(".community-vote-rank-ticker").forEach((btn) => {
    btn.addEventListener("click", () => openSocialTicker(btn.dataset.ticker));
  });
}

async function submitCommunityVote() {
  const tickerInput = byId("communityVoteTicker");
  const raw = (tickerInput?.value || "").trim();
  const ticker = raw ? resolveCommunityTickerInput(raw) : "";
  if (!ticker) { showAppToast("투표할 종목을 입력해주세요."); return; }
  if (!communityVoteSelectedChoice) { showAppToast("매수 또는 매도를 선택해주세요."); return; }
  const url = communityApiUrl("/community/vote");
  if (!url) { showAppToast("투표 기능을 사용할 수 없습니다."); return; }
  const btn = byId("communityVoteSubmit");
  if (btn) btn.disabled = true;
  try {
    const voteBody = await mirWithTurnstile({ ticker, choice: communityVoteSelectedChoice, clientId: getCommunityClientId() });
    const res = await fetch(url, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(voteBody),
    });
    const data = await res.json();
    if (!res.ok) {
      showAppToast(communityErrorMessage(data, res.status, "투표에 실패했습니다."), 3200);
      return;
    }
    // 서버가 받아준 표를 즉시 반영(§4-③). 서버 응답의 vote 가 없으면 보낸 값으로.
    const accepted = data.vote && data.vote.ticker ? data.vote : { ticker, choice: communityVoteSelectedChoice, at: new Date().toISOString() };
    const prev = communityVoteMyToday ? { ticker: communityVoteMyToday.ticker, choice: communityVoteMyToday.choice } : null;
    communityVoteMyToday = { ticker: accepted.ticker, choice: accepted.choice, at: accepted.at };
    communityVoteLocal = { vote: communityVoteMyToday, prev, until: Date.now() + COMMUNITY_OVERLAY_TTL_MS };
    communityVoteSelectedChoice = null;
    if (tickerInput) tickerInput.value = "";
    renderCommunityVote({ optimistic: true });
  } catch (err) {
    showAppToast((err && err.message) || "투표에 실패했습니다.", 3200);
  } finally {
    if (btn) btn.disabled = false;
  }
}

// ===== 관리자 신고 내역 패널 =====
// 패널 HTML 은 한 번 받아 캐시한다. 예전엔 renderCommunityBoard() 가 매번 이 함수를
// 불러서 12초 폴링마다 관리자 키가 실려 나갔다 — 이제 네트워크 요청은 탭 진입·명시적
// 새로고침(=fetchCommunityPosts 의 비-silent 경로)에서만 일어나고, 보드 재렌더는
// paintCommunityAdminPanel() 로 캐시본만 다시 붙인다.
let communityAdminPanelHtml = "";

function paintCommunityAdminPanel() {
  const panel = byId("communityAdminPanel");
  if (!panel) return;
  if (!isCommunityAdmin()) { panel.hidden = true; panel.innerHTML = ""; return; }
  if (!communityAdminPanelHtml) return; // 아직 한 번도 못 받았으면 직전 상태 유지
  panel.hidden = false;
  panel.innerHTML = communityAdminPanelHtml;
  bindCommunityAdminPanel(panel);
}

function bindCommunityAdminPanel(panel) {
  byId("communityAdminRefresh")?.addEventListener("click", () => renderCommunityAdminPanel());
  panel.querySelectorAll(".community-admin-delete").forEach((btn) => {
    btn.addEventListener("click", () => adminDeleteCommunityPost(btn.dataset.id));
  });
}

async function renderCommunityAdminPanel() {
  const panel = byId("communityAdminPanel");
  if (!panel) return;
  if (!isCommunityAdmin()) { panel.hidden = true; panel.innerHTML = ""; communityAdminPanelHtml = ""; return; }
  const url = communityApiUrl("/community/reports");
  if (!url) { panel.hidden = true; return; }
  try {
    // 워커 라우트는 `GET /community/reports` 하나뿐이다(yahoo-proxy.js:1641). 키는 헤더로만.
    const res = await fetch(url, { method: "GET", headers: communityAdminHeaders(), cache: "no-store" });
    const data = await res.json();
    if (!res.ok) {
      communityAdminPanelHtml = `<div class="community-admin-head"><strong>관리자 · 신고 내역</strong></div><p class="muted">${escapeHtml(communityErrorMessage(data, res.status, "권한 확인 실패(키를 확인하세요)."))}</p>`;
      panel.hidden = false;
      panel.innerHTML = communityAdminPanelHtml;
      return;
    }
    const posts = data.posts || [];
    communityAdminPanelHtml = `
      <div class="community-admin-head">
        <strong>관리자 · 신고 내역 ${posts.length}건</strong>
        <button type="button" class="ghost compact-btn" id="communityAdminRefresh">새로고침</button>
      </div>
      ${posts.length ? posts.map((p) => `
        <div class="community-admin-item">
          <div class="community-admin-item-head">
            <span class="community-admin-count">신고 ${p.reportCount}</span>
            ${p.ticker ? `<span class="community-post-tag">${escapeHtml(stockLabel(p.ticker))}</span>` : ""}
            <span class="community-post-author">${escapeHtml(p.author || "익명")}</span>
            <time class="muted">${escapeHtml(formatCommunityTime(p.createdAt))}</time>
            <button type="button" class="ghost compact-btn community-admin-delete" data-id="${escapeHtml(p.id)}">글 삭제</button>
          </div>
          <p class="community-admin-item-body">${escapeHtml(p.content)}</p>
          <p class="community-admin-reasons muted">사유: ${escapeHtml((p.reports || []).map((r) => r.reason || "(없음)").join(" · "))}</p>
        </div>
      `).join("") : `<p class="muted">신고된 글이 없습니다.</p>`}
    `;
    panel.hidden = false;
    panel.innerHTML = communityAdminPanelHtml;
    bindCommunityAdminPanel(panel);
  } catch (_) {
    panel.hidden = true;
  }
}

async function adminDeleteCommunityPost(id) {
  if (!id) return;
  if (!await showAppConfirm("이 글을 삭제할까요?", { title: "관리자 삭제", okLabel: "삭제", danger: true })) return;
  const url = communityApiUrl("/community");
  if (!url) return;
  try {
    const res = await fetch(url, {
      method: "DELETE",
      headers: communityAdminHeaders(),
      // body.adminKey 는 구 워커 폴백(한 릴리스 유지). 새 워커는 X-Admin-Key 헤더를 본다.
      body: JSON.stringify({ id, clientId: getCommunityClientId(), adminKey: getCommunityAdminKey() }),
    });
    const data = await res.json();
    if (!res.ok) { showAppToast(communityErrorMessage(data, res.status, "삭제에 실패했습니다."), 3200); return; }
    await fetchCommunityPosts({ silent: true });
    renderCommunityAdminPanel();
  } catch (err) {
    showAppToast((err && err.message) || "삭제 실패", 3200);
  }
}

// ----- 작성 후 내 글로 스크롤 + 강조 -----
function communityHighlightPost(id) {
  setTimeout(() => {
    const feed = byId("communityFeed");
    const el = feed?.querySelector(`.community-post[data-id="${CSS.escape(id)}"]`);
    if (!el) return;
    el.scrollIntoView({ behavior: "smooth", block: "center" });
    el.classList.add("is-mine-new");
    setTimeout(() => el.classList.remove("is-mine-new"), 2400);
  }, 120);
}

// ----- 새 글/댓글 배너 -----
function communityCollectIds(posts) {
  const postIds = new Set();
  const commentIds = new Set();
  (posts || []).forEach((p) => {
    postIds.add(p.id);
    (Array.isArray(p.comments) ? p.comments : []).forEach((c) => commentIds.add(c.id));
  });
  return { postIds, commentIds };
}

function communityUpdateNewBanner(posts) {
  const { postIds, commentIds } = communityCollectIds(posts);
  if (communitySeenPostIds === null) {
    communitySeenPostIds = postIds;
    communitySeenCommentIds = commentIds;
    return;
  }
  let newPosts = 0;
  let newComments = 0;
  postIds.forEach((id) => { if (!communitySeenPostIds.has(id)) newPosts += 1; });
  commentIds.forEach((id) => { if (!communitySeenCommentIds.has(id)) newComments += 1; });
  communityNewCount += newPosts + newComments;
  const banner = byId("communityNewBanner");
  if (banner && communityNewCount > 0) {
    banner.hidden = false;
    banner.textContent = `새 소식 ${communityNewCount}건 · 맨 위로`;
  }
  communitySeenPostIds = postIds;
  communitySeenCommentIds = commentIds;
}

function communityClearNewBanner() {
  communityNewCount = 0;
  const banner = byId("communityNewBanner");
  if (banner) { banner.hidden = true; banner.textContent = ""; }
}

async function toggleCommunityLike(postId) {
  if (!postId) return;
  const url = communityApiUrl("/community/like");
  if (!url) {
    showAppToast("게시판을 일시적으로 사용할 수 없습니다.");
    return;
  }
  const clientId = getCommunityClientId();
  // 낙관적 업데이트(서버 응답 전 즉시 반영). 서버가 좋아요 누른 사람 목록을
  // 더 이상 내려주지 않으므로 집계값(likeCount/liked)만 뒤집는다.
  const cached = communityPostsCache.find((p) => p.id === postId);
  if (cached) {
    const liked = communityLikedByMe(cached);
    cached.liked = !liked;
    cached.likeCount = Math.max(0, communityLikeCount(cached) + (liked ? -1 : 1));
    delete cached.likes;   // 옛 워커가 준 배열이 남아 있으면 판정이 엇갈린다
    renderCommunityBoard();
  }
  try {
    const res = await fetch(url, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ postId, clientId }),
    });
    const data = await res.json();
    if (!res.ok) {
      showAppToast(communityErrorMessage(data, res.status, "공감 처리에 실패했습니다."), 3200);
      await fetchCommunityPosts({ silent: true }); // 실패면 서버 상태로 되돌린다
      return;
    }
    // 서버 집계값(likeCount/liked)을 즉시 병합해 그린다. 바로 다시 읽으면 KV 지연으로
    // 되돌아갈 수 있으므로 재조회는 poll 에 맡기고, poll 이 옛값을 줘도 오버레이가 덮는다.
    communityMergeLike(postId, data.likeCount, data.liked);
    renderCommunityBoard();
  } catch (err) {
    await fetchCommunityPosts({ silent: true });
  }
}

// 댓글의 작성자를 멘션하며 답글 입력칸을 연다(@닉네임 프리필).
function openCommunityReplyWithMention(postId, author) {
  const feed = byId("communityFeed");
  if (!feed) return;
  communityReplyPostId = postId;
  renderCommunityBoard();
  const input = feed.querySelector(`.community-reply-input[data-post-id="${CSS.escape(postId)}"]`);
  if (input) {
    const mention = `@${String(author || "익명").trim()} `;
    if (!input.value.startsWith(mention)) input.value = mention + input.value;
    input.focus();
    const end = input.value.length;
    try { input.setSelectionRange(end, end); } catch (_) {}
  }
}

// 인기 종목 토론 랭킹(글 수 기준 TOP5) 칩 렌더 + 클릭 시 해당 종목 필터.
function renderCommunityHotTickersPanel() {
  const box = byId("communityHotTickers");
  if (!box) return;
  const counts = new Map();
  communityPostsCache.forEach((p) => {
    if (p.ticker) counts.set(p.ticker, (counts.get(p.ticker) || 0) + 1);
  });
  const top = [...counts.entries()].sort((a, b) => b[1] - a[1]).slice(0, 5);
  if (!top.length) {
    box.hidden = true;
    box.innerHTML = "";
    return;
  }
  const activeTicker = resolveCommunityTickerInput(byId("communityFilterTicker")?.value || "", { requireKnown: false });
  box.hidden = false;
  box.innerHTML = `
    <span class="community-hot-tickers-label">인기 종목</span>
    ${top.map(([ticker, count]) => `
      <button type="button" class="community-hot-ticker${activeTicker === ticker ? " is-active" : ""}" data-ticker="${escapeHtml(ticker)}">
        ${escapeHtml(stockLabel(ticker))}<em>${count}</em>
      </button>
    `).join("")}
    ${activeTicker ? `<button type="button" class="community-hot-ticker community-hot-clear" data-clear="1">전체 보기</button>` : ""}
  `;
  box.querySelectorAll(".community-hot-ticker[data-ticker]").forEach((btn) => {
    btn.addEventListener("click", () => {
      applyCommunityBoardTickerFilter(btn.dataset.ticker);
      renderCommunityBoard();
    });
  });
  box.querySelector(".community-hot-clear")?.addEventListener("click", () => {
    const input = byId("communityFilterTicker");
    if (input) input.value = "";
    communityBoardTickerFilter = "";
    communityBoardPage = 1;
    renderCommunityBoard();
  });
}

function filterCommunityPostsView(posts) {
  const filterMode = byId("communityFilter")?.value || "all";
  const filterTicker = resolveCommunityTickerInput(byId("communityFilterTicker")?.value || "", { requireKnown: false });
  const hidden = getCommunityHiddenIds();
  let filtered = posts.filter((p) => !hidden.has(p.id));
  if (filterMode === "mine") {
    filtered = filtered.filter((p) => communityIsMine(p));
  } else if (filterMode === "watchlist") {
    const set = new Set((Array.isArray(watchlist) ? watchlist : []).map((t) => String(t).toUpperCase()));
    filtered = filtered.filter((p) => p.ticker && set.has(String(p.ticker).toUpperCase()));
  }
  if (filterTicker) {
    filtered = filtered.filter((p) => p.ticker === filterTicker);
  }
  // 정렬: 인기순(공감+댓글) / 댓글순 / 최신순
  if (communitySortMode === "popular") {
    filtered.sort((a, b) =>
      (communityLikeCount(b) + communityCommentCount(b)) - (communityLikeCount(a) + communityCommentCount(a))
      || communityTimeVal(b) - communityTimeVal(a));
  } else if (communitySortMode === "comments") {
    filtered.sort((a, b) => communityCommentCount(b) - communityCommentCount(a) || communityTimeVal(b) - communityTimeVal(a));
  } else {
    filtered.sort((a, b) => communityTimeVal(b) - communityTimeVal(a));
  }
  return filtered;
}

function renderCommunityBoard() {
  const feed = byId("communityFeed");
  const meta = byId("communityBoardMeta");
  const nickInput = byId("communityNickname");
  if (!feed || !meta) return;

  if (nickInput && !nickInput.value) nickInput.value = getCommunityNickname();

  const filterTicker = resolveCommunityTickerInput(byId("communityFilterTicker")?.value || "", { requireKnown: false });
  const posts = filterCommunityPostsView(communityPostsCache);
  const mentionRe = communityMentionRegex();

  renderCommunityHotTickersPanel();
  // 네트워크 요청 없이 캐시된 관리자 패널만 다시 붙인다(갱신은 탭 진입·새로고침에서).
  paintCommunityAdminPanel();

  if (communityFetchPromise && !communityPostsCache.length && !communityBoardError) {
    meta.textContent = "글을 불러오는 중…";
    feed.innerHTML = `<div class="community-empty">게시판을 연결하는 중입니다.</div>`;
    return;
  }

  if (!posts.length) {
    const hiddenOnly = getCommunityHiddenIds().size;
    meta.innerHTML = escapeHtml(communityBoardError ? "글을 불러오지 못했습니다." : "아직 등록된 글이 없습니다. 첫 글을 남겨보세요.")
      + (hiddenOnly ? ` · <button type="button" class="ghost compact-btn" id="communityShowHidden">숨긴 글 ${hiddenOnly}개 · 모두 보기</button>` : "");
    byId("communityShowHidden")?.addEventListener("click", () => {
      clearCommunityHiddenIds();
      showAppToast("숨긴 글을 다시 표시합니다.");
      renderCommunityBoard();
    });
    feed.innerHTML = `<div class="community-empty">${communityBoardError ? "게시판 연결을 확인한 뒤 새로고침해 주세요." : "트렌딩 탭에서 관심 종목을 보고, 종목 없이도 시장 의견을 남길 수 있습니다."}</div>`;
    renderCommunityPagination(0);
    return;
  }

  // 10개 단위 페이지네이션
  const totalPages = Math.max(1, Math.ceil(posts.length / COMMUNITY_PAGE_SIZE));
  if (communityBoardPage > totalPages) communityBoardPage = totalPages;
  if (communityBoardPage < 1) communityBoardPage = 1;
  const pageStart = (communityBoardPage - 1) * COMMUNITY_PAGE_SIZE;
  const pagePosts = posts.slice(pageStart, pageStart + COMMUNITY_PAGE_SIZE);

  // 신고해서 가려 둔 글은 되돌릴 방법이 없었다(clearCommunityHiddenIds 가 호출되지 않음).
  const hiddenCount = getCommunityHiddenIds().size;
  meta.innerHTML = escapeHtml(`${posts.length}개 글${filterTicker ? ` · ${stockLabel(filterTicker)} 필터` : ""}`
    + (totalPages > 1 ? ` · ${communityBoardPage}/${totalPages}페이지` : ""))
    + (hiddenCount ? ` · <button type="button" class="ghost compact-btn" id="communityShowHidden">숨긴 글 ${hiddenCount}개 · 모두 보기</button>` : "");
  byId("communityShowHidden")?.addEventListener("click", () => {
    clearCommunityHiddenIds();
    showAppToast("숨긴 글을 다시 표시합니다.");
    renderCommunityBoard();
  });

  // 재렌더(특히 12초 자동 새로고침) 시 작성 중이던 댓글 입력이 사라지지 않도록
  // 열려 있는 답글 입력칸의 내용·커서·포커스를 미리 보존한다.
  const openReply = communityReplyPostId
    ? feed.querySelector(`.community-reply-input[data-post-id="${CSS.escape(communityReplyPostId)}"]`)
    : null;
  const replyDraft = openReply
    ? {
        value: openReply.value,
        start: openReply.selectionStart,
        end: openReply.selectionEnd,
        focused: document.activeElement === openReply,
      }
    : null;

  feed.innerHTML = pagePosts.map((post) => {
    const stock = post.ticker ? stockByTicker(post.ticker) : null;
    const canDelete = communityIsMine(post);
    const comments = Array.isArray(post.comments) ? post.comments : [];
    const replyOpen = communityReplyPostId === post.id;
    // 신고 누적 자동 숨김: 서버(hiddenByReports)가 작성자 본인에게만 이 마커를 실어
    // 준다 — 다른 사용자 목록에서는 글 자체가 빠지므로, 본인에게 상태를 안내한다.
    const hiddenByReports = Number(post.hiddenByReports) || 0;
    return `
      <article class="community-post${hiddenByReports ? " community-post-hidden" : ""}" data-id="${escapeHtml(post.id)}">
        ${hiddenByReports ? `
          <p class="muted" style="margin:0 0 6px;font-size:12px;padding:6px 10px;border:1px solid rgba(245,158,11,.35);border-radius:8px;background:rgba(245,158,11,.08);">
            신고 누적으로 숨김 처리됨 (신고 ${hiddenByReports}건) · 이 글은 작성자에게만 보입니다.
          </p>` : ""}
        <div class="community-post-head">
          ${post.ticker
            ? `<button type="button" class="ticker-pill community-post-ticker" data-ticker="${escapeHtml(post.ticker)}" title="이 종목 글만 보기">${escapeHtml(stockLabel(post.ticker))}</button>`
            : `<span class="community-post-tag">일반</span>`}
          ${communityAvatarHtml(post.author)}
          <span class="community-post-author">${escapeHtml(post.author || "익명")}</span>
          <time class="muted">${escapeHtml(formatCommunityTime(post.createdAt))}</time>
        </div>
        ${stock ? `<p class="community-post-company muted">${escapeHtml(stock.company)} · 당일 ${fmtDailyPct(stock.changePct)}</p>` : ""}
        ${post.ticker ? communityMiniChartHtml(post.ticker) : ""}
        <p class="community-post-body">${highlightCommunityMentions(escapeHtml(post.content), mentionRe)}</p>
        ${comments.length ? `
          <div class="community-comments">
            ${comments.map((comment) => {
              const canDeleteComment = communityIsMine(comment);
              const commentHidden = Number(comment.hiddenByReports) || 0;
              return `
                <div class="community-comment" data-comment-id="${escapeHtml(comment.id)}">
                  ${commentHidden ? `<p class="muted" style="margin:0 0 4px;font-size:var(--fs-cap);">신고 누적으로 숨김 처리됨 (신고 ${commentHidden}건) · 작성자에게만 보입니다.</p>` : ""}
                  <div class="community-comment-head">
                    <span class="community-comment-author">${escapeHtml(comment.author || "익명")}</span>
                    <time class="muted">${escapeHtml(formatCommunityTime(comment.createdAt))}</time>
                    <div class="community-comment-actions">
                      <button type="button" class="ghost compact-btn community-comment-reply" data-post-id="${escapeHtml(post.id)}" data-author="${escapeHtml(comment.author || "익명")}">답글</button>
                      ${canDeleteComment ? `<button type="button" class="ghost compact-btn community-comment-delete" data-post-id="${escapeHtml(post.id)}" data-comment-id="${escapeHtml(comment.id)}">삭제</button>` : ""}
                    </div>
                  </div>
                  <p class="community-comment-body">${highlightCommunityMentions(escapeHtml(comment.content), mentionRe)}</p>
                </div>
              `;
            }).join("")}
          </div>
        ` : ""}
        <div class="community-post-actions">
          <button type="button" class="ghost compact-btn community-post-like${communityLikedByMe(post) ? " is-liked" : ""}" data-post-id="${escapeHtml(post.id)}" aria-pressed="${communityLikedByMe(post)}"><span class="community-like-count">${communityLikeCount(post)}</span></button>
          <button type="button" class="ghost compact-btn community-post-reply" data-post-id="${escapeHtml(post.id)}">${comments.length ? `댓글 ${comments.length}개 · 답글` : "댓글 달기"}</button>
          ${post.ticker ? `<button type="button" class="ghost compact-btn community-post-analyze" data-ticker="${escapeHtml(post.ticker)}">종목 분석</button>` : ""}
          ${canDelete
            ? `<button type="button" class="ghost compact-btn community-post-delete" data-id="${escapeHtml(post.id)}">삭제</button>`
            : `<button type="button" class="ghost compact-btn community-post-report" data-post-id="${escapeHtml(post.id)}" title="부적절한 글 신고">신고</button>`}
        </div>
        ${replyOpen ? `
          <div class="community-reply-form">
            <textarea class="community-reply-input" data-post-id="${escapeHtml(post.id)}" rows="2" placeholder="댓글을 입력하세요 (2자 이상)"></textarea>
            <div class="community-reply-actions">
              <button type="button" class="community-reply-submit" data-post-id="${escapeHtml(post.id)}">댓글 등록</button>
              <button type="button" class="ghost community-reply-cancel" data-post-id="${escapeHtml(post.id)}">취소</button>
              <span class="community-reply-hint muted">Ctrl·⌘+Enter로 등록</span>
            </div>
          </div>
        ` : ""}
      </article>
    `;
  }).join("");

  feed.querySelectorAll(".community-post-ticker").forEach((btn) => {
    btn.addEventListener("click", () => {
      applyCommunityBoardTickerFilter(btn.dataset.ticker);
      renderCommunityBoard();
    });
  });
  feed.querySelectorAll(".community-post-analyze").forEach((btn) => {
    btn.addEventListener("click", () => {
      openSocialTicker(btn.dataset.ticker);
      scrollCommunityToChart();
    });
  });
  feed.querySelectorAll(".community-post-like").forEach((btn) => {
    btn.addEventListener("click", () => toggleCommunityLike(btn.dataset.postId));
  });
  feed.querySelectorAll(".community-post-report").forEach((btn) => {
    btn.addEventListener("click", () => reportCommunityPost(btn.dataset.postId));
  });
  feed.querySelectorAll(".community-comment-reply").forEach((btn) => {
    btn.addEventListener("click", () => openCommunityReplyWithMention(btn.dataset.postId, btn.dataset.author));
  });
  feed.querySelectorAll(".community-post-delete").forEach((btn) => {
    btn.addEventListener("click", () => deleteCommunityPost(btn.dataset.id));
  });
  feed.querySelectorAll(".community-post-reply").forEach((btn) => {
    btn.addEventListener("click", () => {
      const postId = btn.dataset.postId;
      communityReplyPostId = communityReplyPostId === postId ? null : postId;
      renderCommunityBoard();
      if (communityReplyPostId === postId) {
        const input = feed.querySelector(`.community-reply-input[data-post-id="${CSS.escape(postId)}"]`);
        input?.focus();
      }
    });
  });
  feed.querySelectorAll(".community-reply-cancel").forEach((btn) => {
    btn.addEventListener("click", () => {
      communityReplyPostId = null;
      renderCommunityBoard();
    });
  });
  // 버튼 클릭과 Ctrl/⌘+Enter 가 같은 in-flight 집합을 본다. 예전엔 키보드 경로에만
  // 가드가 없어서 연타하면 같은 댓글이 두 번 등록됐다.
  const submitReply = async (postId, btn) => {
    if (!postId || communityCommentInFlight.has(postId)) return;
    const input = feed.querySelector(`.community-reply-input[data-post-id="${CSS.escape(postId)}"]`);
    communityCommentInFlight.add(postId);
    const prevLabel = btn ? btn.textContent : "";
    if (btn) { btn.disabled = true; btn.textContent = "등록 중…"; }
    try {
      await postCommunityComment(postId, input?.value || "");
    } finally {
      communityCommentInFlight.delete(postId);
      // 성공 시 폼이 재렌더로 사라지지만, 실패 시엔 버튼을 되살린다.
      if (btn) { btn.disabled = false; btn.textContent = prevLabel; }
    }
  };
  feed.querySelectorAll(".community-reply-submit").forEach((btn) => {
    btn.addEventListener("click", () => submitReply(btn.dataset.postId, btn));
  });
  // Ctrl/⌘ + Enter 로 댓글 바로 등록
  feed.querySelectorAll(".community-reply-input").forEach((input) => {
    input.addEventListener("keydown", (event) => {
      if ((event.ctrlKey || event.metaKey) && event.key === "Enter") {
        event.preventDefault();
        const postId = input.dataset.postId;
        submitReply(postId, feed.querySelector(`.community-reply-submit[data-post-id="${CSS.escape(postId)}"]`));
      }
    });
  });
  feed.querySelectorAll(".community-comment-delete").forEach((btn) => {
    btn.addEventListener("click", () => deleteCommunityComment(btn.dataset.postId, btn.dataset.commentId));
  });

  // 보존해 둔 답글 입력 내용·커서·포커스를 복원한다.
  if (replyDraft && communityReplyPostId) {
    const nextReply = feed.querySelector(`.community-reply-input[data-post-id="${CSS.escape(communityReplyPostId)}"]`);
    if (nextReply) {
      nextReply.value = replyDraft.value;
      if (replyDraft.focused) {
        nextReply.focus();
        try { nextReply.setSelectionRange(replyDraft.start, replyDraft.end); } catch (_) {}
      }
    }
  }

  renderCommunityPagination(totalPages);
}

// 10개 단위 페이지네이션 컨트롤(< 1 2 3 >). totalPages<=1 이면 숨김.
function renderCommunityPagination(totalPages) {
  const box = byId("communityPagination");
  if (!box) return;
  if (!totalPages || totalPages <= 1) {
    box.hidden = true;
    box.innerHTML = "";
    return;
  }
  const page = communityBoardPage;
  const go = (p) => {
    communityBoardPage = Math.min(totalPages, Math.max(1, p));
    renderCommunityBoard();
    byId("communityFeed")?.scrollIntoView({ behavior: "smooth", block: "start" });
  };
  // 현재 페이지 주변 최대 5개 번호만 노출
  const windowSize = 5;
  let from = Math.max(1, page - 2);
  let to = Math.min(totalPages, from + windowSize - 1);
  from = Math.max(1, to - windowSize + 1);
  const nums = [];
  for (let p = from; p <= to; p++) nums.push(p);
  box.hidden = false;
  box.innerHTML = `
    <button type="button" class="community-page-btn" data-page="${page - 1}" ${page <= 1 ? "disabled" : ""}>‹</button>
    ${from > 1 ? `<button type="button" class="community-page-btn" data-page="1">1</button>${from > 2 ? `<span class="community-page-ellipsis">…</span>` : ""}` : ""}
    ${nums.map((p) => `<button type="button" class="community-page-btn${p === page ? " is-active" : ""}" data-page="${p}">${p}</button>`).join("")}
    ${to < totalPages ? `${to < totalPages - 1 ? `<span class="community-page-ellipsis">…</span>` : ""}<button type="button" class="community-page-btn" data-page="${totalPages}">${totalPages}</button>` : ""}
    <button type="button" class="community-page-btn" data-page="${page + 1}" ${page >= totalPages ? "disabled" : ""}>›</button>
  `;
  box.querySelectorAll(".community-page-btn").forEach((btn) => {
    if (btn.disabled) return;
    btn.addEventListener("click", () => go(Number(btn.dataset.page)));
  });
}

async function fetchCommunityPosts({ silent = false } = {}) {
  const url = communityApiUrl("/community");
  if (!url) {
    communityBoardError = "board_unavailable";
    communityPostsCache = [];
    renderCommunityBoard();
    return;
  }
  if (!silent) {
    const meta = byId("communityBoardMeta");
    if (meta) meta.textContent = "글을 불러오는 중…";
    // 관리자 신고 내역은 여기서만 새로 받는다(탭 진입·새로고침 버튼·삭제 직후).
    // 12초 폴링은 silent 라 타지 않는다 — 예전엔 보드 렌더마다 키가 나갔다.
    renderCommunityAdminPanel();
  }
  if (communityFetchPromise) return communityFetchPromise;

  communityFetchPromise = (async () => {
    try {
      // 서버가 "이 글이 요청자 것인가"를 판정할 수 있게 내 clientId 를 보낸다.
      // 응답에는 남의 clientId 가 실리지 않고 mine/liked 불리언만 온다.
      const listUrl = `${url}${url.includes("?") ? "&" : "?"}clientId=${encodeURIComponent(getCommunityClientId())}`;
      const res = await fetch(listUrl, { cache: "no-store" });
      const data = await res.json();
      if (!res.ok && data.error !== "no_community_kv") {
        throw new Error(communityErrorMessage(data, res.status, `HTTP ${res.status}`));
      }
      communityBoardError = data.error === "no_community_kv" ? "no_community_kv" : "";
      // 서버 목록 위에 아직 수렴 안 된 내 글·댓글·좋아요를 얹는다(id dedupe → 멱등).
      communityPostsCache = communityApplyOverlay(Array.isArray(data.posts) ? data.posts : []);
      communityUpdateNewBanner(communityPostsCache);
    } catch (err) {
      if (!silent) communityBoardError = (err && err.message) || "네트워크 오류";
      else if (!communityPostsCache.length) communityBoardError = (err && err.message) || "네트워크 오류";
    } finally {
      communityFetchPromise = null;
      if (currentTab === "community" && communitySubTab === "board") {
        // 자동(silent) 새로고침이 답글 작성 중인 입력칸을 건드리지 않도록,
        // 사용자가 답글 입력칸에 포커스를 둔 동안에는 재렌더를 건너뛴다.
        const active = document.activeElement;
        const typingReply = silent && active && active.classList
          && active.classList.contains("community-reply-input");
        if (!typingReply) renderCommunityBoard();
      }
      if (currentTab === "search" && searchSubTab === "analysis" && selectedTicker) {
        const base = stockByTicker(selectedTicker);
        if (base) renderStockEvents(applyLive(withDetail(base)));
      }
    }
  })();

  return communityFetchPromise;
}

async function postCommunityMessage() {
  const nickInput = byId("communityNickname");
  const contentInput = byId("communityContent");
  const postBtn = byId("communityPost");
  const author = (nickInput?.value || "").trim() || "익명";
  setCommunityNickname(author);
  const rawTicker = (byId("communityTicker")?.value || "").trim();
  const ticker = rawTicker ? resolveCommunityTickerInput(rawTicker) : "";
  const content = (contentInput?.value || "").trim();
  if (!content || content.length < 2) {
    showAppToast("의견을 2자 이상 입력해주세요.");
    return;
  }
  const url = communityApiUrl("/community");
  if (!url) {
    showAppToast("게시판을 일시적으로 사용할 수 없습니다.");
    return;
  }
  if (postBtn) postBtn.disabled = true;
  try {
    const postBody = await mirWithTurnstile({
      author,
      ticker: ticker || "",
      content,
      clientId: getCommunityClientId(),
    });
    const res = await fetch(url, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(postBody),
    });
    const data = await res.json();
    if (!res.ok) {
      showAppToast(communityErrorMessage(data, res.status, "글 등록에 실패했습니다."), 3200);
      return;
    }
    if (contentInput) contentInput.value = "";
    communityBoardError = "";
    // 내 새 글이 필터/정렬에 가려지지 않도록 보기 상태를 초기화한 뒤 글로 스크롤·강조한다.
    const filterEl = byId("communityFilter");
    const tickerEl = byId("communityFilterTicker");
    const sortEl = byId("communitySort");
    if (filterEl) filterEl.value = "all";
    if (tickerEl) tickerEl.value = "";
    if (sortEl) sortEl.value = "latest";
    communityBoardTickerFilter = "";
    communitySortMode = "latest";
    communityBoardPage = 1;
    communityClearNewBanner();
    // 서버가 돌려준 글을 즉시 병합해 그린다(§4-③) — KV 폴백에선 곧바로 다시 읽어도
    // 안 보일 수 있다. 재조회는 조용히 뒤따르고, 옛 목록이 와도 오버레이가 글을 유지한다.
    if (data.post && data.post.id) communityMergePost(data.post);
    renderCommunityBoard();
    if (data.post && data.post.id) communityHighlightPost(data.post.id);
    fetchCommunityPosts({ silent: true });
  } catch (err) {
    showAppToast((err && err.message) || "글 등록에 실패했습니다.", 3200);
  } finally {
    if (postBtn) postBtn.disabled = false;
  }
}

async function postCommunityComment(postId, rawContent) {
  const content = String(rawContent || "").trim();
  if (!postId || content.length < 2) {
    showAppToast("댓글을 2자 이상 입력해주세요.");
    return;
  }
  const nickInput = byId("communityNickname");
  const author = (nickInput?.value || "").trim() || getCommunityNickname() || "익명";
  setCommunityNickname(author);
  const url = communityApiUrl("/community/comment");
  if (!url) {
    showAppToast("게시판을 일시적으로 사용할 수 없습니다.");
    return;
  }
  try {
    const commentBody = await mirWithTurnstile({
      postId,
      author,
      content,
      clientId: getCommunityClientId(),
    });
    const res = await fetch(url, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(commentBody),
    });
    const data = await res.json();
    if (!res.ok) {
      showAppToast(communityErrorMessage(data, res.status, "댓글 등록에 실패했습니다."), 3200);
      return;
    }
    communityReplyPostId = null;
    communityBoardError = "";
    if (data.comment && data.comment.id) communityMergeComment(data.postId || postId, data.comment);
    renderCommunityBoard();
    fetchCommunityPosts({ silent: true });
  } catch (err) {
    showAppToast((err && err.message) || "댓글 등록에 실패했습니다.", 3200);
  }
}

async function deleteCommunityComment(postId, commentId) {
  if (!postId || !commentId) return;
  if (!await showAppConfirm("이 댓글을 삭제할까요?", { title: "댓글 삭제", okLabel: "삭제", danger: true })) return;
  const url = communityApiUrl("/community/comment");
  if (!url) return;
  try {
    const res = await fetch(url, {
      method: "DELETE",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        postId,
        commentId,
        clientId: getCommunityClientId(),
      }),
    });
    const data = await res.json();
    if (!res.ok) {
      showAppToast(data.error === "forbidden" ? "본인 댓글만 삭제할 수 있습니다." : communityErrorMessage(data, res.status, "댓글 삭제에 실패했습니다."), 3200);
      return;
    }
    await fetchCommunityPosts();
  } catch (err) {
    showAppToast((err && err.message) || "댓글 삭제에 실패했습니다.", 3200);
  }
}

async function deleteCommunityPost(id) {
  if (!id) return;
  if (!await showAppConfirm("이 글을 삭제할까요?", { title: "글 삭제", okLabel: "삭제", danger: true })) return;
  const url = communityApiUrl("/community");
  if (!url) return;
  try {
    const res = await fetch(url, {
      method: "DELETE",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ id, clientId: getCommunityClientId() }),
    });
    const data = await res.json();
    if (!res.ok) {
      showAppToast(data.error === "forbidden" ? "본인 글만 삭제할 수 있습니다." : communityErrorMessage(data, res.status, "삭제에 실패했습니다."), 3200);
      return;
    }
    await fetchCommunityPosts();
  } catch (err) {
    showAppToast((err && err.message) || "삭제에 실패했습니다.", 3200);
  }
}

async function clearCommunityPostsMine() {
  if (!await showAppConfirm("이 브라우저에서 작성한 글을 모두 삭제할까요? 되돌릴 수 없습니다.", { title: "내 글 전체 삭제", okLabel: "모두 삭제", danger: true })) return;
  const url = communityApiUrl("/community/clear");
  if (!url) return;
  try {
    const res = await fetch(url, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ clientId: getCommunityClientId() }),
    });
    const data = await res.json();
    if (!res.ok) {
      showAppToast(communityErrorMessage(data, res.status, "삭제에 실패했습니다."), 3200);
      return;
    }
    await fetchCommunityPosts();
  } catch (err) {
    showAppToast((err && err.message) || "삭제에 실패했습니다.", 3200);
  }
}

function setupCommunityBoard() {
  const nickInput = byId("communityNickname");
  const postBtn = byId("communityPost");
  if (!postBtn) return;

  if (nickInput) {
    nickInput.value = getCommunityNickname();
    nickInput.addEventListener("change", () => setCommunityNickname(nickInput.value));
    nickInput.addEventListener("blur", () => setCommunityNickname(nickInput.value));
  }

  postBtn.addEventListener("click", () => {
    postCommunityMessage().then(() => {
      if (currentTab !== "community" || communitySubTab !== "board") {
        activateTab("community", { push: true, sub: "board" });
      }
    });
  });

  // Turnstile 위젯 스크립트는 쓰기 폼에 처음 들어갈 때만 받는다(사이트 키가 없으면 무동작).
  byId("communityContent")?.addEventListener("focus", mirTurnstilePreload, { once: true });
  byId("communityVoteTicker")?.addEventListener("focus", mirTurnstilePreload, { once: true });
  byId("communityFeed")?.addEventListener("focusin", (event) => {
    if (event.target && event.target.classList && event.target.classList.contains("community-reply-input")) mirTurnstilePreload();
  });

  // 본문 Ctrl/⌘+Enter 로 바로 등록
  byId("communityContent")?.addEventListener("keydown", (event) => {
    if ((event.ctrlKey || event.metaKey) && event.key === "Enter") {
      event.preventDefault();
      postBtn.click();
    }
  });

  byId("communityRefresh")?.addEventListener("click", () => fetchCommunityPosts());
  byId("communityFilter")?.addEventListener("change", () => {
    communityBoardPage = 1;
    renderCommunityBoard();
  });
  byId("communitySort")?.addEventListener("change", (event) => {
    communitySortMode = event.target.value || "latest";
    communityBoardPage = 1;
    renderCommunityBoard();
  });
  byId("communityFilterTicker")?.addEventListener("input", () => {
    clearTimeout(setupCommunityBoard._filterTimer);
    setupCommunityBoard._filterTimer = setTimeout(() => {
      communityBoardPage = 1;
      renderCommunityBoard();
    }, 200);
  });
  byId("communityClearMine")?.addEventListener("click", clearCommunityPostsMine);

  const miniToggle = byId("communityMiniChartToggle");
  if (miniToggle) {
    miniToggle.checked = communityShowMiniChart;
    miniToggle.addEventListener("change", () => {
      communityShowMiniChart = miniToggle.checked;
      window.safeStorage.set(COMMUNITY_MINICHART_KEY, communityShowMiniChart ? "1" : "0");
      renderCommunityBoard();
    });
  }

  byId("communityNewBanner")?.addEventListener("click", () => {
    communityClearNewBanner();
    byId("communityFeed")?.scrollIntoView({ behavior: "smooth", block: "start" });
  });

  // ----- 투표 페이지 -----
  const voteChoices = byId("communityVoteChoices");
  if (voteChoices) {
    voteChoices.querySelectorAll(".community-vote-choice").forEach((btn) => {
      btn.addEventListener("click", () => {
        communityVoteSelectedChoice = communityVoteSelectedChoice === btn.dataset.choice ? null : btn.dataset.choice;
        voteChoices.querySelectorAll(".community-vote-choice").forEach((b) =>
          b.classList.toggle("is-selected", b.dataset.choice === communityVoteSelectedChoice));
      });
    });
  }
  byId("communityVoteSubmit")?.addEventListener("click", submitCommunityVote);
  const rankTabs = byId("communityVoteRankTabs");
  if (rankTabs) {
    rankTabs.querySelectorAll(".community-rank-tab").forEach((btn) => {
      btn.addEventListener("click", () => {
        communityVotePeriod = btn.dataset.period || "day";
        rankTabs.querySelectorAll(".community-rank-tab").forEach((b) =>
          b.classList.toggle("is-active", b.dataset.period === communityVotePeriod));
        fetchCommunityVotes();
      });
    });
  }
  setupTickerAutocomplete("communityVoteTicker");
}

