/* 버무 화면 동작. 자바스크립트가 없어도 기본 기능(등록·검색·저장)은 폼으로 동작하고,
   여기서는 화면을 다시 불러오지 않는 편의 기능만 더한다. 사용자 글은 항상 textContent 로 넣는다(XSS 방지). */
(function () {
  'use strict';
  var $ = function (sel, root) { return (root || document).querySelector(sel); };
  var $$ = function (sel, root) { return Array.prototype.slice.call((root || document).querySelectorAll(sel)); };

  // ---------- 상단 메뉴: 스크롤하면 그림자로 본문과 구분 ----------
  var header = $('.rm-header');
  if (header) {
    var onScroll = function () { header.classList.toggle('is-scrolled', window.scrollY > 4); };
    window.addEventListener('scroll', onScroll, {passive: true});
    onScroll();
  }

  // ---------- 알림 ----------
  var toastTimer;
  function toast(message) {
    var t = $('#rm-toast');
    if (!t) return;
    t.textContent = message;
    t.hidden = false;
    clearTimeout(toastTimer);
    toastTimer = setTimeout(function () { t.hidden = true; }, 3500);
  }
  document.addEventListener('click', function (e) {
    var btn = e.target.closest('[data-dismiss]');
    if (btn) btn.closest('.rm-alert').remove();
    var close = e.target.closest('[data-close]');
    if (close) close.closest('dialog').close();
    var open = e.target.closest('[data-open-dialog]');
    if (open) document.getElementById(open.dataset.openDialog).showModal();
  });

  // ---------- 삭제처럼 되돌릴 수 없는 작업은 한 번 더 묻기 ----------
  $$('form[data-confirm]').forEach(function (form) {
    form.addEventListener('submit', function (e) { if (!window.confirm(form.dataset.confirm)) e.preventDefault(); });
  });

  // ---------- 필터 선택을 바꾸면 바로 적용 ----------
  $$('form[data-autosubmit] select').forEach(function (s) { s.addEventListener('change', function () { s.form.submit(); }); });

  // ---------- 비밀번호 보기 ----------
  $$('[data-pw-toggle]').forEach(function (btn) {
    btn.addEventListener('click', function () {
      var input = document.getElementById(btn.dataset.pwToggle);
      var show = input.type === 'password';
      input.type = show ? 'text' : 'password';
      btn.textContent = show ? '숨기기' : '보기';
      btn.setAttribute('aria-label', show ? '비밀번호 숨기기' : '비밀번호 보기');
      btn.setAttribute('aria-pressed', String(show));
    });
  });

  // ---------- AI 호출처럼 오래 걸리는 폼: 두 번 누르지 않게 ----------
  $$('form[data-loading-form]').forEach(function (form) {
    form.addEventListener('submit', function () {
      $$('button:not([type=button])', form.closest('.rm-workgrid') || form).forEach(function (b) {
        b.classList.add('is-loading');
        setTimeout(function () { b.disabled = true; }, 0); // 제출이 끝난 뒤 비활성화
      });
      var status = $('[data-loading-status]');
      if (status) status.textContent = 'AI가 두 레시피를 분석하고 있어요. 화면을 닫지 말고 기다려 주세요.';
      // 기다리는 동안 지금 어떤 일을 하는지 단계로 보여 준다 (실제 시간은 같아도 덜 지루하게)
      var progress = $('[data-progress]');
      if (progress) {
        var steps = $$('li', progress), i = 0;
        progress.hidden = false;
        if (progress.getBoundingClientRect().top > window.innerHeight) progress.scrollIntoView({block: 'center'});  // 휴대폰 아래 바로 눌렀을 때
        steps[0].classList.add('is-active');
        var timer = setInterval(function () {
          if (i >= steps.length - 1) { clearInterval(timer); return; }
          steps[i].classList.remove('is-active');
          steps[i].classList.add('is-done');
          i += 1;
          steps[i].classList.add('is-active');
        }, 3500);
      }
    });
  });

  // ---------- [− 2인분 +] ----------
  function setStepper(el, value) {
    var min = Number(el.dataset.min), max = Number(el.dataset.max);
    value = Math.min(max, Math.max(min, value));
    el.dataset.value = value;
    $('output', el).textContent = value + '인분';
    $('[data-step="-1"]', el).disabled = value <= min;
    $('[data-step="1"]', el).disabled = value >= max;
    var hidden = $('input[type=hidden]', el);
    if (hidden) hidden.value = value;
    el.dispatchEvent(new CustomEvent('stepper:change', {detail: value, bubbles: true}));
  }
  $$('[data-stepper]').forEach(function (el) {
    $$('[data-step]', el).forEach(function (b) {
      b.addEventListener('click', function () { setStepper(el, Number(el.dataset.value) + Number(b.dataset.step)); });
    });
  });

  // ---------- 재료량 표시 (app/recipe_util.py 의 format_quantity 와 같은 규칙) ----------
  var WHOLE = ['개', '알', '마리', '모', '캔', '봉', '봉지'];
  var HALF = ['공기', '대', '장', '쪽', '송이', '줄기', '컵', '큰술', '작은술', '줌'];
  function plain(v) { v = Math.round(v * 1000) / 1000; return v === 0.5 ? '1/2' : String(v); }
  function rmQuantity(q, unit, factor) {
    if (q === '' || q === null || isNaN(q)) return '';
    q = Number(q);
    if (factor === 1) return plain(q);
    var v = Math.round(q * factor * 1000) / 1000;
    if (WHOLE.indexOf(unit) >= 0) {
      if (Number.isInteger(v)) return String(v);
      var lo = Math.max(1, Math.floor(v)), hi = Math.floor(v) + 1;
      return lo === hi ? String(hi) : lo + '~' + hi;
    }
    if (HALF.indexOf(unit) >= 0) return plain(Math.max(0.5, Math.round(v * 2) / 2));
    if (unit === 'g' || unit === 'ml') return String(Math.max(1, Math.round(v)));
    return String(Math.round(v * 10) / 10);
  }
  var detailStepper = $('#detail-servings');
  if (detailStepper) {
    var base = Number(detailStepper.dataset.value);
    detailStepper.addEventListener('stepper:change', function (e) {
      $$('[data-servings-sync]').forEach(function (inp) { inp.value = e.detail; });  // 장보기에 담을 때도 이 인분으로
      $$('#detail-ingredients [data-qty]').forEach(function (td) {
        td.textContent = rmQuantity(td.dataset.qty, td.dataset.unit, e.detail / base) + td.dataset.unit;
      });
    });
  }

  // ---------- 상세: 요리 모드 (단계별 큰 글씨 · 화면 꺼짐 방지 · 단계 속 시간으로 타이머) ----------
  var recipeData = $('#recipe-data') ? JSON.parse($('#recipe-data').textContent) : null;
  var cook = $('#cook-dialog');
  var cookIndex = 0, wakeLock = null, timers = [];
  // 단계 글에서 시간 찾기: '3분', '1시간 30분', '30초', '2~3분'(긴 쪽)
  function findTimes(text) {
    var out = [], seen = {}, re = /(?:(\d+)\s*시간\s*)?(?:(\d+)\s*(?:~|-)\s*)?(\d+)\s*(분|초)|(\d+)\s*시간/g, m;
    while ((m = re.exec(text))) {
      var sec;
      if (m[5]) sec = Number(m[5]) * 3600;
      else sec = (m[1] ? Number(m[1]) * 3600 : 0) + Number(m[3]) * (m[4] === '분' ? 60 : 1);
      if (sec >= 10 && sec <= 6 * 3600 && !seen[sec]) { seen[sec] = 1; out.push({sec: sec, label: m[0].replace(/\s+/g, ' ').trim()}); }
    }
    return out.slice(0, 3);
  }
  function clock(sec) {
    var h = Math.floor(sec / 3600), m = Math.floor(sec % 3600 / 60), s = sec % 60;
    return (h ? h + ':' + String(m).padStart(2, '0') : m) + ':' + String(s).padStart(2, '0');
  }
  function beep() {
    try {
      var ctx = new (window.AudioContext || window.webkitAudioContext)();
      [0, .35, .7].forEach(function (t) {
        var o = ctx.createOscillator(), g = ctx.createGain();
        o.frequency.value = 880; o.connect(g); g.connect(ctx.destination);
        g.gain.setValueAtTime(.25, ctx.currentTime + t); g.gain.exponentialRampToValueAtTime(.001, ctx.currentTime + t + .3);
        o.start(ctx.currentTime + t); o.stop(ctx.currentTime + t + .3);
      });
    } catch (e) {}
    if (navigator.vibrate) navigator.vibrate([300, 150, 300, 150, 300]);
  }
  function renderTimers() {
    var box = $('#cook-timers');
    box.textContent = '';
    timers.forEach(function (t) {
      var left = Math.max(0, Math.round((t.end - Date.now()) / 1000));
      var chip = el('button', 'rm-cook-timer' + (left === 0 ? ' is-done' : ''), (left === 0 ? '⏰ ' + t.label + ' 끝!' : '⏱ ' + clock(left)));
      chip.type = 'button';
      chip.setAttribute('aria-label', left === 0 ? t.label + ' 타이머 끝. 눌러서 닫기' : t.label + ' 타이머 ' + clock(left) + ' 남음. 눌러서 멈추기');
      chip.addEventListener('click', function () { timers.splice(timers.indexOf(t), 1); renderTimers(); });
      box.appendChild(chip);
    });
    box.hidden = !timers.length;
  }
  setInterval(function () {
    if (!timers.length) return;
    timers.forEach(function (t) {
      if (!t.rang && Date.now() >= t.end) { t.rang = true; beep(); toast(t.label + '이 지났어요.'); }
    });
    renderTimers();
  }, 1000);
  function lockScreen() {
    if (!('wakeLock' in navigator) || !cook.open) return;
    navigator.wakeLock.request('screen').then(function (l) { wakeLock = l; $('#cook-awake').hidden = false; }).catch(function () {});
  }
  function unlockScreen() { if (wakeLock) { wakeLock.release().catch(function () {}); wakeLock = null; } }
  document.addEventListener('visibilitychange', function () { if (document.visibilityState === 'visible' && cook && cook.open) lockScreen(); });
  function renderCook() {
    var steps = recipeData.steps, n = steps.length, text = steps[cookIndex];
    $('#cook-count').textContent = (cookIndex + 1) + ' / ' + n;
    $('#cook-bar').style.width = ((cookIndex + 1) / n * 100) + '%';
    $('#cook-step').textContent = text;
    var img = $('#cook-img'), src = (recipeData.step_images || [])[cookIndex];
    img.hidden = !src;
    if (src) { img.src = src; img.alt = (cookIndex + 1) + '단계 사진'; }
    var tbox = $('#cook-step-timers');
    tbox.textContent = '';
    findTimes(text).forEach(function (t) {
      var b = el('button', 'rm-btn rm-btn-secondary', '⏱ ' + t.label + ' 타이머');
      b.type = 'button';
      b.addEventListener('click', function () {
        timers.push({end: Date.now() + t.sec * 1000, label: t.label, rang: false});
        renderTimers();
        toast(t.label + ' 타이머를 시작했어요. 화면 위에 남은 시간이 보여요.');
      });
      tbox.appendChild(b);
    });
    $('#cook-prev').disabled = cookIndex === 0;
    $('#cook-next').textContent = cookIndex === n - 1 ? '다 만들었어요' : '다음 단계 →';
  }
  function cookIngredients() {
    var ul = $('#cook-ing-list');
    ul.textContent = '';
    $$('#detail-ingredients tr').forEach(function (tr) {
      var li = el('li');
      li.appendChild(el('span', '', tr.cells[0].innerText.trim()));
      li.appendChild(el('b', '', tr.cells[1].innerText.trim()));
      ul.appendChild(li);
    });
    var sv = $('#detail-servings');
    $('#cook-ing-servings').textContent = (sv ? sv.dataset.value : recipeData.servings) + '인분 기준';
  }
  function openCook() {
    cookIndex = 0;
    renderCook();
    cookIngredients();
    $('#cook-ing').hidden = true;
    cook.showModal();
    lockScreen();
    rmEvent('cook_open');
  }
  if (recipeData && cook) {
    $$('[data-cook]').forEach(function (b) { b.addEventListener('click', openCook); });
    $('#cook-prev').addEventListener('click', function () { if (cookIndex > 0) { cookIndex--; renderCook(); } });
    $('#cook-next').addEventListener('click', function () {
      if (cookIndex === recipeData.steps.length - 1) {
        cook.close();
        rmEvent('cook_finish');
        toast('수고했어요! 아래 ‘만들어 봤어요’에 별점과 사진을 남겨 주세요.');
        var rv = document.getElementById('reviews');
        if (rv) rv.scrollIntoView({behavior: 'smooth'});
      } else { cookIndex++; renderCook(); }
    });
    $('#cook-ing-toggle').addEventListener('click', function () {
      var box = $('#cook-ing');
      box.hidden = !box.hidden;
      this.setAttribute('aria-expanded', String(!box.hidden));
    });
    cook.addEventListener('close', unlockScreen);
    cook.addEventListener('keydown', function (e) {
      if (e.key === 'ArrowRight') $('#cook-next').click();
      if (e.key === 'ArrowLeft' && cookIndex > 0) $('#cook-prev').click();
    });
    var sx = null;  // 옆으로 밀어서 넘기기
    cook.addEventListener('touchstart', function (e) { sx = e.touches[0].clientX; }, {passive: true});
    cook.addEventListener('touchend', function (e) {
      if (sx === null) return;
      var dx = e.changedTouches[0].clientX - sx;
      sx = null;
      if (Math.abs(dx) < 60) return;
      if (dx < 0 && cookIndex < recipeData.steps.length - 1) { cookIndex++; renderCook(); }
      if (dx > 0 && cookIndex > 0) { cookIndex--; renderCook(); }
    });
    $('[data-copy-recipe]').addEventListener('click', function () {
      var servings = detailStepper ? Number(detailStepper.dataset.value) : recipeData.servings;
      var lines = $$('#detail-ingredients tr').map(function (tr) { return '- ' + tr.cells[0].innerText.trim() + ' ' + tr.cells[1].innerText.trim(); });
      copyText(recipeData.title + '\n' + servings + '인분' + (recipeData.cook_time_min ? ' · ' + recipeData.cook_time_min + '분' : '') + '\n\n재료\n' + lines.join('\n') +
        '\n\n조리 순서\n' + recipeData.steps.map(function (s, i) { return (i + 1) + '. ' + s; }).join('\n') +
        '\n\n작성자: ' + recipeData.author + ' · 버무');
    });
  }
  function copyText(text) {
    if (navigator.clipboard && window.isSecureContext) {
      navigator.clipboard.writeText(text).then(function () { toast('클립보드에 복사했어요.'); }, function () { window.prompt('아래 내용을 복사해 주세요.', text); });
    } else {
      window.prompt('아래 내용을 복사해 주세요.', text);
    }
  }
  $$('[data-copy-text]').forEach(function (b) { b.addEventListener('click', function () { copyText(b.dataset.copyText); }); });
  window.rmToast = toast;      // 아래 다른 묶음(장보기·공유)에서도 쓴다
  window.rmCopy = copyText;

  // ---------- 좋아요 · 즐겨찾기: 화면을 다시 불러오지 않고 켜고 끄기 ----------
  $$('form[data-ajax-toggle]').forEach(function (form) {
    form.addEventListener('submit', function (e) {
      if (!window.fetch) return;
      e.preventDefault();
      var btn = $('button', form);
      btn.disabled = true;
      fetch(form.action, {method: 'POST', body: new FormData(form), headers: {'Accept': 'application/json'}, credentials: 'same-origin'})
        .then(function (r) { if (!r.ok) throw new Error(r.status); return r.json(); })
        .then(function (data) {
          btn.setAttribute('aria-pressed', String(data.on));
          if (form.dataset.ajaxToggle === 'bookmark') {
            $('.rm-star', btn).textContent = data.on ? '★' : '☆';
            var label = $('[data-bookmark-label]', btn);
            if (label) label.textContent = data.on ? '즐겨찾기 해제' : '즐겨찾기';
          } else {
            $('[data-like-icon]', btn).textContent = data.on ? '♥' : '♡';
            $$('[data-like-count]').forEach(function (el) { el.textContent = data.count; });
            $$('.rm-meta-item.liked, .rm-meta-item:has([data-like-count])').forEach(function (el) { el.classList.toggle('liked', data.on); });
          }
          toast(data.message);
        })
        .catch(function () { form.submit(); }) // 실패하면 일반 제출로 다시 시도
        .finally(function () { btn.disabled = false; });
    });
  });

  // ---------- 사진 올리기: 보내기 전에 화면에서 알맞은 크기로 줄이고(휴대폰 사진 4~10MB → 0.5MB 안팎), 미리 보기 ----------
  var PHOTO_MAX_SIDE = 1600, PHOTO_SHRINK_OVER = 1.2 * 1024 * 1024, photoBusy = 0;
  function setFormBusy(form, on) {
    photoBusy += on ? 1 : -1;
    if (form) $$('button[type=submit], button:not([type])', form).forEach(function (b) { b.disabled = photoBusy > 0; });
  }
  function shrinkPhoto(input) {
    var file = input.files && input.files[0];
    if (!file || !/^image\/(jpeg|png|webp)$/.test(file.type) || !window.createImageBitmap || !window.DataTransfer) return Promise.resolve();
    return createImageBitmap(file).then(function (bmp) {
      var scale = Math.min(1, PHOTO_MAX_SIDE / Math.max(bmp.width, bmp.height));
      if (scale === 1 && file.size <= PHOTO_SHRINK_OVER) return;
      var canvas = document.createElement('canvas');
      canvas.width = Math.round(bmp.width * scale); canvas.height = Math.round(bmp.height * scale);
      var ctx = canvas.getContext('2d');
      ctx.fillStyle = '#fff'; ctx.fillRect(0, 0, canvas.width, canvas.height);  // 투명한 PNG 는 흰 바탕으로
      ctx.drawImage(bmp, 0, 0, canvas.width, canvas.height);
      return new Promise(function (resolve) {
        canvas.toBlob(function (blob) {
          if (blob && blob.size < file.size) {
            var dt = new DataTransfer();
            dt.items.add(new File([blob], file.name.replace(/\.\w+$/, '') + '.jpg', {type: 'image/jpeg'}));
            input.files = dt.files;
          }
          resolve();
        }, 'image/jpeg', 0.86);
      });
    }).catch(function () {});  // 줄이지 못하면 원본 그대로 보낸다 (서버가 다시 줄인다)
  }
  function resetPhotoBox(box) {
    var img = $('[data-photo-preview]', box), clear = $('[data-photo-clear]', box), label = $('[data-photo-pick-label]', box);
    var id = box.parentNode.querySelector('[data-step-photo-id]');
    if (img) { img.hidden = true; img.removeAttribute('src'); }
    if (clear) clear.hidden = true;
    if (label) label.textContent = '+ 이 단계 사진 (선택)';
    if (id) id.value = '';
    $$('input[type=file]', box).forEach(function (f) { f.value = ''; });
  }
  document.addEventListener('change', function (e) {
    var input = e.target.closest('input[type=file][data-resize-photo]');
    if (!input) return;
    var form = input.form;
    setFormBusy(form, true);
    shrinkPhoto(input).then(function () {
      setFormBusy(form, false);
      var box = input.closest('[data-photo-box]');
      if (!box || !input.files || !input.files[0]) return;
      var img = $('[data-photo-preview]', box), clear = $('[data-photo-clear]', box), label = $('[data-photo-pick-label]', box);
      var remove = $('[data-photo-remove]', box);
      if (img) { img.src = URL.createObjectURL(input.files[0]); img.hidden = false; img.style.opacity = ''; }
      if (clear) clear.hidden = false;
      if (label) label.textContent = '사진 바꾸기';
      if (remove) remove.checked = false;
    });
  });
  document.addEventListener('click', function (e) {
    var clear = e.target.closest('[data-photo-clear]');
    if (clear) resetPhotoBox(clear.closest('[data-photo-box]'));
  });
  document.addEventListener('change', function (e) {
    var remove = e.target.closest('[data-photo-remove]');
    if (!remove) return;
    var img = $('[data-photo-preview]', remove.closest('[data-photo-box]'));
    if (img) img.style.opacity = remove.checked ? '.3' : '';
  });

  // ---------- 레시피 등록·수정: 재료·단계 줄 추가/삭제/이동 ----------
  function renumberSteps() {
    $$('#step-rows [data-step-row]').forEach(function (row, i, all) {
      var label = $('[data-step-label]', row), area = $('textarea', row), file = $('[data-step-photo-file]', row);
      area.id = 'step-' + (i + 1);
      if (file) file.name = 'step_photo_file_' + (i + 1);  // 사진이 단계를 따라가도록 화면 순서대로 번호
      label.htmlFor = area.id;
      label.textContent = '단계 ' + (i + 1);
      $('[data-move="-1"]', row).disabled = i === 0;
      $('[data-move="1"]', row).disabled = i === all.length - 1;
    });
  }
  function addFromTemplate(templateId, containerId) {
    var node = document.getElementById(templateId).content.firstElementChild.cloneNode(true);
    document.getElementById(containerId).appendChild(node);
    var first = $('input, textarea', node);
    if (first) first.focus();
    renumberSteps();
  }
  if ($('#ingredient-rows')) {
    $('[data-add-ingredient]').addEventListener('click', function () { addFromTemplate('ingredient-template', 'ingredient-rows'); });
    $('[data-add-step]').addEventListener('click', function () { addFromTemplate('step-template', 'step-rows'); });
    document.addEventListener('click', function (e) {
      var remove = e.target.closest('[data-remove-row]');
      if (remove) {
        var row = remove.closest('[data-ingredient-row], [data-step-row]');
        var siblings = row.parentNode.children.length;
        if (siblings > 1) row.remove();
        else { $$('input, textarea', row).forEach(function (i) { i.value = ''; }); $$('[data-photo-box]', row).forEach(resetPhotoBox); }
        renumberSteps();
      }
      var move = e.target.closest('[data-move]');
      if (move) {
        var step = move.closest('[data-step-row]');
        if (move.dataset.move === '-1' && step.previousElementSibling) step.parentNode.insertBefore(step, step.previousElementSibling);
        if (move.dataset.move === '1' && step.nextElementSibling) step.parentNode.insertBefore(step.nextElementSibling, step);
        renumberSteps();
        move.focus();
      }
    });
    renumberSteps();
  }

  // ---------- AI 믹스: 원본 고르기 · 목표 예시 · 분량 요약 ----------
  // 고르기 창의 레시피·'잘 맞는 짝꿍' 버튼 (짝꿍 버튼은 궁합이 바뀔 때 새로 그려지므로 문서 전체에서 받는다)
  document.addEventListener('click', function (e) {
    var b = e.target.closest('[data-pick]');
    if (!b || !$('#' + b.dataset.pick + '-id')) return;
    var kind = b.dataset.pick;
    $('#' + kind + '-id').value = b.dataset.id;
    $('#' + kind + '-name').textContent = b.dataset.title;
    $('#' + kind + '-meta').textContent = b.dataset.meta;
    $('#summary-' + kind).textContent = b.dataset.title;
    var barNames = $('[data-bar-names]');
    if (barNames) barNames.textContent = $('#summary-own').textContent + ' + ' + $('#summary-other').textContent;
    $$('[data-pick="' + kind + '"]').forEach(function (x) {
      if (x.closest('dialog')) x.setAttribute('aria-current', String(x.dataset.id === b.dataset.id));
    });
    var dlg = b.closest('dialog');
    if (dlg) dlg.close();
    refreshPairing(kind === 'own');
  });

  // ---------- 예상 궁합: 고를 때마다 바로 다시 계산 (AI 사용 없음) ----------
  var pairBox = $('[data-pair-box]');
  function el(tag, cls, text) {
    var x = document.createElement(tag);
    if (cls) x.className = cls;
    if (text !== undefined) x.textContent = text;
    return x;
  }
  function renderPair(pair) {
    if (!pairBox) return;
    var barScore = $('[data-bar-score]');
    if (barScore) { barScore.textContent = pair ? (pair.same ? '같은 요리' : pair.score + '%') : ''; barScore.className = 'rm-score-badge ' + (pair ? pair.level : ''); }
    var note = $('.rm-match-note', pairBox);
    $$('.rm-match-head, .rm-match-meter, .rm-match-reasons', pairBox).forEach(function (x) { x.remove(); });
    if (!pair) return;
    var head = el('div', 'rm-match-head');
    head.appendChild(el('span', 'rm-match-dot ' + pair.level));
    var title = el('span', 'rm-match-title', pair.same ? '' : '예상 궁합 ');
    if (pair.same) {
      title.appendChild(el('b', '', pair.label));  // 같은 요리의 두 버전: % 대신 안내
    } else {
      title.appendChild(el('b', '', pair.score + '%'));
      title.appendChild(document.createTextNode(' · ' + pair.label));
    }
    head.appendChild(title);
    var ul = el('ul', 'rm-match-reasons');
    pair.reasons.forEach(function (why) { ul.appendChild(el('li', '', why)); });
    pairBox.insertBefore(head, note);
    if (!pair.same) {
      var meter = el('div', 'rm-match-meter ' + pair.level);
      var bar = el('span');
      bar.style.width = pair.score + '%';
      meter.appendChild(bar);
      pairBox.insertBefore(meter, note);
    }
    pairBox.insertBefore(ul, note);
  }
  function renderPartners(list) {
    var box = $('[data-partners]');
    if (!box) return;
    box.textContent = '';
    list.forEach(function (p) {
      var b = el('button', 'rm-partner ' + p.level);
      b.type = 'button';
      b.dataset.pick = 'other';
      b.dataset.id = p.id;
      b.dataset.title = p.title;
      b.dataset.meta = p.meta;
      b.appendChild(el('span', '', p.title));
      b.appendChild(el('b', '', p.score + '%'));
      box.appendChild(b);
    });
  }
  function renderScores(scores, reorder) {
    var dlg = $('#other-dialog');
    if (!dlg) return;
    var opts = $$('[data-pick="other"]', dlg);
    opts.forEach(function (o) {
      var s = scores[o.dataset.id], badge = $('[data-score-badge]', o);
      if (!badge) return;
      badge.textContent = s === undefined ? '' : s + '%';
      badge.className = 'rm-score-badge ' + (s === undefined ? '' : s >= 70 ? 'good' : s >= 45 ? 'try' : 'bold');
    });
    if (reorder) {  // 기준 레시피(A)가 바뀌면 궁합 높은 순으로 다시 정렬
      var box = opts.length ? opts[0].parentNode : null;
      opts.sort(function (x, y) { return (scores[y.dataset.id] || -1) - (scores[x.dataset.id] || -1); })
        .forEach(function (o) { box.appendChild(o); });
    }
  }
  function refreshPairing(baseChanged) {
    if (!pairBox || !window.fetch) return;
    var a = $('#own-id') && $('#own-id').value, b = $('#other-id') && $('#other-id').value;
    if (!a) return;
    fetch(pairBox.dataset.url + '?a=' + encodeURIComponent(a) + (b ? '&b=' + encodeURIComponent(b) : ''),
          {headers: {'Accept': 'application/json'}, credentials: 'same-origin'})
      .then(function (r) { if (!r.ok) throw new Error(r.status); return r.json(); })
      .then(function (data) {
        renderPair(data.pair);
        if (baseChanged) renderPartners(data.partners);
        renderScores(data.scores, baseChanged);
      })
      .catch(function () { /* 궁합은 참고용이라 실패해도 조용히 넘어간다 */ });
  }
  // 고르기 창의 이름 검색 (공공 레시피까지 들어가 목록이 길어서)
  $$('[data-dialog-filter]').forEach(function (input) {
    input.addEventListener('input', function () {
      var q = input.value.replace(/\s+/g, '');
      $$('[data-pick="' + input.dataset.dialogFilter + '"]').forEach(function (b) {
        b.hidden = q !== '' && b.dataset.title.replace(/\s+/g, '').indexOf(q) === -1;
      });
    });
  });
  $$('[data-goal]').forEach(function (b) {
    b.addEventListener('click', function () {
      $('#goal').value = b.dataset.goal;
      $$('[data-goal]').forEach(function (x) { x.setAttribute('aria-pressed', String(x === b)); });
    });
  });
  var mixStepper = $('#mix-servings');
  if (mixStepper) mixStepper.addEventListener('stepper:change', function (e) { $('#summary-servings').textContent = e.detail + '인분'; });

  // ---------- 원본과 비교: 유형 필터 · 강조 켜고 끄기 ----------
  $$('[data-change-filter]').forEach(function (b) {
    b.addEventListener('click', function () {
      var f = b.dataset.changeFilter, count = 0;
      $$('[data-change]').forEach(function (c) {
        c.hidden = !(f === 'all' || (f === 'changed' && c.dataset.change !== 'keep') || c.dataset.change === f);
        if (!c.hidden) count++;
      });
      $$('[data-change-filter]').forEach(function (x) { x.setAttribute('aria-pressed', String(x === b)); });
      $('[data-change-count]').textContent = (f === 'all' ? '유지 항목을 포함해 ' : '') + count + '개 항목 표시';
    });
  });
  var hl = $('[data-highlight-toggle]');
  if (hl) hl.addEventListener('change', function () { $('#comparison-board').classList.toggle('rm-no-highlights', !hl.checked); });

  // ---------- 저장할 재료 입력칸: 자동완성 ('달' → 달걀). 쉼표로 여러 개를 쓸 때는 마지막 재료만 추천 ----------
  var savedInput = $('#saved-input');
  if (savedInput) {
    var sList = $('#saved-suggestions'), sOptions = [], sActive = -1, sTimer = null, sSeq = 0;
    var S_ALIAS = {'계란': '달걀', '에그': '달걀', '후춧가루': '후추', '통깨': '참깨'};
    var sNorm = function (s) { s = s.replace(/\s+/g, ''); return S_ALIAS[s] || s; };
    var alreadySaved = [];
    try { alreadySaved = JSON.parse(($('#pantry-form') || {dataset: {}}).dataset.saved || '[]').map(sNorm); } catch (err) { alreadySaved = []; }
    var parts = function () { return savedInput.value.split(/[,、]/); };
    var lastPart = function () { var p = parts(); return p[p.length - 1].trim(); };
    var typed = function () { return parts().slice(0, -1).map(function (p) { return sNorm(p.trim()); }).filter(Boolean); };
    function sHide() { sList.hidden = true; savedInput.setAttribute('aria-expanded', 'false'); savedInput.removeAttribute('aria-activedescendant'); sActive = -1; }
    function sMark(i) {
      sActive = i;
      $$('[role=option]', sList).forEach(function (o, k) { o.setAttribute('aria-selected', String(k === i)); });
      if (i >= 0) savedInput.setAttribute('aria-activedescendant', 'saved-suggest-' + i);
    }
    function sPick(o) {
      var p = parts(); p[p.length - 1] = (p.length > 1 ? ' ' : '') + o.name;
      savedInput.value = p.join(',') + ', ';
      sHide(); savedInput.focus();
    }
    function sRender(query, items) {
      var skip = typed();
      sOptions = items.map(function (o) {
        var n = sNorm(o.name);
        return {name: o.name, alias: o.alias, saved: alreadySaved.indexOf(n) >= 0, disabled: alreadySaved.indexOf(n) >= 0 || skip.indexOf(n) >= 0};
      });
      sList.replaceChildren();
      if (!sOptions.length) { sHide(); return; }
      sOptions.forEach(function (o, i) {
        var li = document.createElement('li');
        li.id = 'saved-suggest-' + i; li.setAttribute('role', 'option'); li.setAttribute('aria-selected', 'false'); li.setAttribute('aria-disabled', String(o.disabled));
        var left = document.createElement('span');
        var at = o.name.indexOf(query);
        if (at >= 0) { var m = document.createElement('mark'); m.textContent = query; left.append(o.name.slice(0, at), m, o.name.slice(at + query.length)); }
        else left.textContent = o.name;
        if (o.alias) { var small = document.createElement('small'); small.textContent = '다른 이름: ' + o.alias; left.appendChild(small); }
        var right = document.createElement('span'); right.className = 'rm-note-right';
        right.textContent = o.saved ? '이미 저장됨' : o.disabled ? '입력함' : '선택';
        li.append(left, right);
        li.addEventListener('pointerdown', function (e) { e.preventDefault(); });
        li.addEventListener('click', function () { if (!o.disabled) sPick(o); });
        sList.appendChild(li);
      });
      sList.hidden = false;
      savedInput.setAttribute('aria-expanded', 'true');
      sMark(sOptions.findIndex(function (o) { return !o.disabled; }));
    }
    function sSuggest() {
      var q = lastPart();
      if (!q) { sHide(); return; }
      var my = ++sSeq;
      fetch(savedInput.dataset.suggestUrl + '?q=' + encodeURIComponent(q), {headers: {'Accept': 'application/json'}})
        .then(function (r) { return r.ok ? r.json() : []; })
        .catch(function () { return []; })
        .then(function (items) { if (my === sSeq && lastPart() === q) sRender(q, items); });
    }
    savedInput.addEventListener('input', function () { clearTimeout(sTimer); sTimer = setTimeout(sSuggest, 150); });
    savedInput.addEventListener('focus', sSuggest);
    savedInput.addEventListener('blur', function () { setTimeout(sHide, 120); });
    savedInput.addEventListener('keydown', function (e) {
      if (e.key === 'Escape') { sHide(); return; }
      if ((e.key === 'ArrowDown' || e.key === 'ArrowUp') && !sList.hidden) {
        e.preventDefault();
        var enabled = sOptions.map(function (o, i) { return o.disabled ? -1 : i; }).filter(function (i) { return i >= 0; });
        if (!enabled.length) return;
        var cur = enabled.indexOf(sActive);
        sMark(enabled[(cur + (e.key === 'ArrowDown' ? 1 : -1) + enabled.length) % enabled.length]);
      }
      // 추천이 열려 있고 하나가 선택돼 있으면 Enter 는 그 재료 넣기, 아니면 그대로 저장
      if (e.key === 'Enter' && !sList.hidden && sActive >= 0 && !sOptions[sActive].disabled) { e.preventDefault(); sPick(sOptions[sActive]); }
    });
  }

  // ---------- 보유 재료: 칩 + 자동완성 ----------
  var input = $('#ingredient-input');
  if (input) {
    var list = $('#ingredient-suggestions'), chips = $('#ingredient-chips'), error = $('#ingredient-error');
    var options = [], active = -1, timer = null, seq = 0;
    var ALIAS = {'계란': '달걀', '에그': '달걀', '후춧가루': '후추', '통깨': '참깨'};  // recipe_util.ALIASES 와 맞춘다
    var norm = function (s) { s = s.replace(/\s+/g, ''); return ALIAS[s] || s; };
    var haveNames = function () { return $$('input[name=have]', chips).map(function (i) { return i.value; }); };
    // 저장된 재료: 이번 재료로 또 넣으려 하면 넣지 않고 알려 준다 (다 떨어졌는데 저장 목록을 안 고친 경우를 위해)
    var saved = [];
    try { saved = JSON.parse($('#pantry-form').dataset.saved || '[]'); } catch (err) { saved = []; }
    var savedName = function (name) { return saved.find(function (s) { return norm(s) === norm(name); }); };
    function savedWarning(name) {
      error.textContent = '‘' + name + '’은(는) 저장된 재료에 이미 있어요. 후보를 찾을 때 자동으로 함께 써요. 다 떨어졌다면 위 저장된 재료에서 ×로 지워 주세요.';
      var chip = $$('.rm-saved-chip').find(function (c) { return norm(c.firstElementChild.textContent) === norm(name); });
      if (chip) { chip.classList.remove('is-flash'); void chip.offsetWidth; chip.classList.add('is-flash'); }
    }

    function addChip(name) {
      name = name.trim().replace(/\s+/g, ' ').slice(0, 40);
      if (!name) { error.textContent = '재료 이름을 입력해 주세요.'; return false; }
      name = ALIAS[name.replace(/\s+/g, '')] || name;
      if (savedName(name)) { savedWarning(savedName(name)); return false; }
      if (haveNames().some(function (h) { return norm(h) === norm(name); })) { error.textContent = '이미 추가한 재료예요.'; return false; }
      var chip = document.createElement('span');
      chip.className = 'rm-chip rm-static';
      chip.dataset.chip = '';
      var text = document.createElement('span'); text.textContent = name;
      var hidden = document.createElement('input'); hidden.type = 'hidden'; hidden.name = 'have'; hidden.value = name;
      var del = document.createElement('button'); del.type = 'button'; del.textContent = '×'; del.dataset.removeChip = '';
      del.setAttribute('aria-label', name + ' 삭제');
      chip.append(text, hidden, del);
      chips.appendChild(chip);
      error.textContent = '';
      return true;
    }
    function addTyped(value) {
      var ok = false;
      value.split(/[,、]/).forEach(function (part) { if (part.trim()) ok = addChip(part) || ok; });
      if (ok) { input.value = ''; hide(); input.focus(); }
    }
    function hide() { list.hidden = true; input.setAttribute('aria-expanded', 'false'); input.removeAttribute('aria-activedescendant'); active = -1; }
    function mark(index) {
      active = index;
      $$('[role=option]', list).forEach(function (o, i) { o.setAttribute('aria-selected', String(i === index)); });
      if (index >= 0) { input.setAttribute('aria-activedescendant', 'suggest-' + index); var el = $('#suggest-' + index); if (el) el.scrollIntoView({block: 'nearest'}); }
    }
    function render(query, items) {
      var have = haveNames().map(norm);
      options = items.map(function (o) { return {name: o.name, alias: o.alias, saved: !!savedName(o.name), disabled: have.indexOf(norm(o.name)) >= 0}; });
      if (!items.some(function (o) { return norm(o.name) === norm(query); })) options.push({name: query, custom: true, saved: !!savedName(query), disabled: have.indexOf(norm(query)) >= 0});
      list.replaceChildren();
      options.forEach(function (o, i) {
        var li = document.createElement('li');
        li.id = 'suggest-' + i; li.setAttribute('role', 'option'); li.setAttribute('aria-selected', 'false'); li.setAttribute('aria-disabled', String(o.disabled));
        var left = document.createElement('span');
        if (o.custom) { left.textContent = '＋ “' + o.name + '” 직접 추가'; }
        else {
          var at = o.name.indexOf(query);
          if (at >= 0) { var m = document.createElement('mark'); m.textContent = query; left.append(o.name.slice(0, at), m, o.name.slice(at + query.length)); }
          else left.textContent = o.name;
          if (o.alias) { var small = document.createElement('small'); small.textContent = '다른 이름: ' + o.alias; left.appendChild(small); }
        }
        var right = document.createElement('span'); right.className = 'rm-note-right';
        right.textContent = o.saved ? '저장된 재료' : o.disabled ? '이미 추가됨' : (o.custom ? '새 재료' : '추가');
        li.append(left, right);
        li.addEventListener('pointerdown', function (e) { e.preventDefault(); });
        li.addEventListener('click', function () { if (o.disabled) { error.textContent = '이미 추가한 재료예요.'; return; } if (addChip(o.name)) { input.value = ''; hide(); input.focus(); } });
        list.appendChild(li);
      });
      list.hidden = false;
      input.setAttribute('aria-expanded', 'true');
      mark(options.findIndex(function (o) { return !o.disabled; }));
    }
    function suggest() {
      var q = input.value.trim();
      if (!q || /[,、]/.test(q)) { hide(); return; }
      var my = ++seq;
      fetch(input.dataset.suggestUrl + '?q=' + encodeURIComponent(q), {headers: {'Accept': 'application/json'}})
        .then(function (r) { return r.ok ? r.json() : []; })
        .catch(function () { return []; })
        .then(function (items) { if (my === seq && input.value.trim() === q) render(q, items); });
    }
    input.addEventListener('input', function () { error.textContent = ''; clearTimeout(timer); timer = setTimeout(suggest, 150); });
    input.addEventListener('focus', suggest);
    input.addEventListener('blur', function () { setTimeout(hide, 120); });
    input.addEventListener('keydown', function (e) {
      if (e.isComposing) return; // 한글 조합 중에는 Enter·방향키를 처리하지 않는다
      if (e.key === 'Escape') { hide(); return; }
      if (e.key === 'ArrowDown' || e.key === 'ArrowUp') {
        e.preventDefault();
        var enabled = options.map(function (o, i) { return o.disabled ? -1 : i; }).filter(function (i) { return i >= 0; });
        if (!enabled.length || list.hidden) return;
        var cur = enabled.indexOf(active);
        mark(enabled[(cur + (e.key === 'ArrowDown' ? 1 : -1) + enabled.length) % enabled.length]);
      }
      if (e.key === 'Enter') {
        e.preventDefault();
        var o = !list.hidden && active >= 0 ? options[active] : null;
        if (o && !o.disabled && addChip(o.name)) { input.value = ''; hide(); } else if (!o) addTyped(input.value);
      }
    });
    $('#ingredient-add').addEventListener('click', function () { addTyped(input.value); });
    chips.addEventListener('click', function (e) { var b = e.target.closest('[data-remove-chip]'); if (b) b.closest('[data-chip]').remove(); });
    $('#pantry-form').addEventListener('submit', function (e) {
      if (input.value.trim()) addTyped(input.value);
      if (!haveNames().length && !saved.length) { e.preventDefault(); error.textContent = '재료를 한 개 이상 추가해 주세요.'; input.focus(); return; }
      input.disabled = true; // 칩으로 옮긴 재료가 add= 로 한 번 더 전송되지 않게
    });
  }
})();

// ---------- 홈 화면에 추가 (PWA) ----------
(function () {
  'use strict';
  if ('serviceWorker' in navigator) {
    window.addEventListener('load', function () {
      navigator.serviceWorker.register('/sw.js').catch(function () { /* 지원하지 않거나 실패해도 사이트는 그대로 */ });
    });
  }
  var standalone = window.matchMedia('(display-mode: standalone)').matches || window.navigator.standalone === true;
  if (standalone) return;  // 이미 홈 화면 아이콘으로 열었으면 안내하지 않는다

  var banner = document.getElementById('rm-install');
  var buttons = Array.prototype.slice.call(document.querySelectorAll('[data-install]'));
  var hint = document.querySelector('[data-install-hint]');
  var KEY = 'rm-install-closed';
  var deferred = null;
  var ua = navigator.userAgent;
  var isIOS = /iphone|ipad|ipod/i.test(ua) || (navigator.platform === 'MacIntel' && navigator.maxTouchPoints > 1);
  var isMobile = isIOS || /android/i.test(ua);

  function closedRecently() {
    try { return Date.now() - Number(localStorage.getItem(KEY) || 0) < 14 * 86400000; } catch (e) { return false; }
  }
  // 처음 온 사람의 첫 화면을 가리지 않게, 페이지를 3번째 볼 때부터 아래 배너를 띄운다 (바닥글 버튼은 바로 보임)
  var views = 0;
  try { views = Number(localStorage.getItem('rm-views') || 0) + 1; localStorage.setItem('rm-views', String(views)); } catch (e) { views = 0; }
  function show() {
    buttons.forEach(function (b) { b.hidden = false; });
    if (banner && isMobile && views >= 3 && !closedRecently()) banner.hidden = false;
  }
  function hide() {
    buttons.forEach(function (b) { b.hidden = true; });
    if (banner) banner.hidden = true;
  }
  function report() {
    fetch('/stats/installed', {method: 'POST', credentials: 'same-origin'}).catch(function () {});
  }

  // 안드로이드 크롬·삼성 인터넷·PC 크롬/엣지: 브라우저가 설치 창을 띄울 수 있을 때 알려 준다
  window.addEventListener('beforeinstallprompt', function (e) {
    e.preventDefault();
    deferred = e;
    show();
  });
  window.addEventListener('appinstalled', function () {
    hide();
    report();
  });

  // 아이폰 사파리는 설치 창을 띄울 수 없어서 방법을 안내한다
  if (isIOS) {
    if (hint) hint.textContent = '아래쪽 공유 버튼 → 홈 화면에 추가를 눌러 주세요.';
    show();
  }

  buttons.forEach(function (b) {
    b.addEventListener('click', function () {
      if (deferred) {
        deferred.prompt();
        deferred.userChoice.then(function (choice) {
          if (choice.outcome === 'accepted') hide();
          deferred = null;
        });
      } else if (isIOS) {
        var t = document.getElementById('rm-toast');
        if (t) {
          t.textContent = '브라우저의 공유 버튼(네모에 위쪽 화살표)을 누르고 "홈 화면에 추가"를 골라 주세요.';
          t.hidden = false;
          setTimeout(function () { t.hidden = true; }, 6000);
        }
        // 아이폰은 설치됐는지 알 수 없어서, 안내를 본 것만으로는 세지 않는다 (아이콘으로 열면 '아이콘으로 열기'에 잡힌다)
      }
    });
  });
  var close = document.querySelector('[data-install-close]');
  if (close) {
    close.addEventListener('click', function () {
      if (banner) banner.hidden = true;
      try { localStorage.setItem(KEY, String(Date.now())); } catch (e) { /* 저장 못 해도 괜찮다 */ }
    });
  }
})();

// ---------- 레시피 사진: 안 열리면 카테고리 기본 그림으로 (단계 사진은 숨김) ----------
document.addEventListener('error', function (e) {
  var img = e.target;
  if (!img || img.tagName !== 'IMG') return;
  if (img.dataset.fallback) {
    var fb = img.dataset.fallback;
    delete img.dataset.fallback;  // 한 번만 (기본 그림도 안 열리면 더 바꾸지 않음)
    img.alt = '';
    img.classList.add('is-default');
    img.src = fb;
  } else if (img.hasAttribute('data-hide-on-error')) {
    img.hidden = true;
  }
}, true);

// 휴대폰 전체 메뉴 (☰): 열고 닫기, Esc·바깥 누르면 닫기, 닫으면 ☰ 버튼으로 포커스 되돌리기
(function () {
  var drawer = document.getElementById('rm-drawer');
  var openBtn = document.querySelector('[data-drawer-open]');
  if (!drawer || !openBtn) return;
  function open() {
    drawer.hidden = false;
    openBtn.setAttribute('aria-expanded', 'true');
    document.body.classList.add('rm-drawer-open');
    requestAnimationFrame(function () { drawer.classList.add('is-open'); });
    var first = drawer.querySelector('.rm-drawer-main a');
    if (first) first.focus({preventScroll: true});
  }
  function close() {
    drawer.classList.remove('is-open');
    openBtn.setAttribute('aria-expanded', 'false');
    document.body.classList.remove('rm-drawer-open');
    setTimeout(function () { drawer.hidden = true; }, 180);
    openBtn.focus({preventScroll: true});
  }
  openBtn.addEventListener('click', open);
  drawer.addEventListener('click', function (e) {
    if (e.target.closest('[data-drawer-close]')) close();
  });
  document.addEventListener('keydown', function (e) {
    if (e.key === 'Escape' && !drawer.hidden) close();
  });
  // 화면이 넓어지면(가로 돌리기 등) 열린 메뉴를 닫는다
  window.addEventListener('resize', function () {
    if (!drawer.hidden && window.innerWidth > 767) close();
  });
})();

// 가로로 넘기는 목록의 ‹ › 버튼: 한 화면만큼 넘기고, 끝에 닿으면 버튼을 흐리게. 넘칠 게 없으면 버튼을 숨긴다
(function () {
  Array.prototype.forEach.call(document.querySelectorAll('[data-scroll-target]'), function (btn) {
    var list = document.getElementById(btn.getAttribute('data-scroll-target'));
    if (!list) return;
    var dir = Number(btn.getAttribute('data-dir')) || 1;
    function update() {
      var max = list.scrollWidth - list.clientWidth;
      btn.hidden = max <= 4;
      btn.disabled = dir < 0 ? list.scrollLeft <= 4 : list.scrollLeft >= max - 4;
    }
    btn.addEventListener('click', function () { list.scrollBy({left: dir * list.clientWidth * 0.9}); });
    list.addEventListener('scroll', update, {passive: true});
    window.addEventListener('resize', update);
    update();
  });
})();


// ---------- 행동 기록 (복사·공유처럼 서버가 모르는 행동만) ----------
function rmEvent(name) {
  var meta = document.querySelector('meta[name="csrf-token"]');
  if (!window.fetch || !meta) return;
  // keepalive: 링크를 눌러 다른 화면으로 넘어가도 기록이 끊기지 않게
  fetch('/events/' + name, {method: 'POST', credentials: 'same-origin', keepalive: true, headers: {'X-CSRFToken': meta.content}}).catch(function () {});
}

// ---------- 공유 창: 휴대폰 공유(카톡·문자 등) · 링크 복사 · 텍스트 복사 · 이미지 저장 ----------
function rmShare(opt) {
  var dlg = document.getElementById('share-dialog');
  if (!dlg) return;
  var q = function (s) { return dlg.querySelector(s); };
  q('#share-title').textContent = opt.title || '공유하기';
  q('[data-share-desc]').textContent = opt.desc || '';
  var img = q('[data-share-img]'), pre = q('[data-share-text]');
  img.hidden = !opt.image; if (opt.image) img.src = opt.image;
  pre.hidden = !opt.text || !!opt.image; pre.textContent = opt.text || '';
  var nativeBtn = q('[data-share-native]'), linkBtn = q('[data-share-copy-link]'), textBtn = q('[data-share-copy-text]'), dl = q('[data-share-download]');
  nativeBtn.hidden = !navigator.share;
  linkBtn.hidden = !opt.url;
  textBtn.hidden = !opt.text;
  dl.hidden = !opt.image; if (opt.image) { dl.href = opt.image; dl.setAttribute('download', opt.imageName || 'bumu.png'); }
  nativeBtn.onclick = function () {
    var data = {title: opt.title};
    if (opt.text) data.text = opt.text;
    if (opt.url) data.url = opt.url;
    navigator.share(data).then(function () { rmEvent(opt.textEvent && !opt.url ? opt.textEvent : 'share_link'); dlg.close(); }).catch(function () {});
  };
  linkBtn.onclick = function () { window.rmCopy(opt.url); rmEvent('share_link'); };
  textBtn.onclick = function () { window.rmCopy(opt.text); rmEvent(opt.textEvent || 'share_link'); };
  dl.onclick = function () { rmEvent('share_image'); };
  var kakaoBtn = q('[data-share-kakao]');
  kakaoBtn.hidden = !document.querySelector('meta[name="kakao-key"]');
  kakaoBtn.onclick = function () { rmKakao(opt); };
  rmEvent('share_open');
  if (dlg.showModal) dlg.showModal(); else dlg.setAttribute('open', '');
}
window.rmShare = rmShare;

// ---------- 카카오톡 공유: 버튼을 누를 때만 카카오 SDK 를 불러온다 (다른 화면은 느려지지 않게) ----------
var KAKAO_SDK = 'https://t1.kakaocdn.net/kakao_js_sdk/2.7.2/kakao.min.js';
function loadKakao(done) {
  if (window.Kakao && window.Kakao.isInitialized && window.Kakao.isInitialized()) { done(); return; }
  var key = document.querySelector('meta[name="kakao-key"]');
  if (!key) return;
  var s = document.createElement('script');
  s.src = KAKAO_SDK; s.crossOrigin = 'anonymous';
  s.onload = function () {
    try { if (!window.Kakao.isInitialized()) window.Kakao.init(key.content); done(); }
    catch (e) { window.rmToast('카카오톡 공유를 준비하지 못했어요. 링크 복사를 써 주세요.'); }
  };
  s.onerror = function () { window.rmToast('카카오톡 공유를 불러오지 못했어요. 링크 복사를 써 주세요.'); };
  document.head.appendChild(s);
}
function absUrl(u) { try { return new URL(u, location.origin).href; } catch (e) { return u; } }
function rmKakao(opt) {
  loadKakao(function () {
    var site = location.origin + '/';
    var link = opt.url ? {mobileWebUrl: opt.url, webUrl: opt.url} : {mobileWebUrl: site, webUrl: site};
    try {
      if (opt.image) {  // 레시피: 공유 카드 그림 + 제목 + [레시피 보기]
        window.Kakao.Share.sendDefault({
          objectType: 'feed',
          content: {title: opt.title || '버무', description: (opt.text || '').slice(0, 200), imageUrl: absUrl(opt.image),
                    imageWidth: 1200, imageHeight: 630, link: link},
          buttons: [{title: '레시피 보기', link: link}]
        });
      } else {  // 장보기 목록 등 글만
        window.Kakao.Share.sendDefault({objectType: 'text', text: (opt.text || opt.title || '').slice(0, 200), link: link,
                                        buttonTitle: '버무 열기'});
      }
      rmEvent('share_kakao');
    } catch (e) { window.rmToast('카카오톡 공유에 실패했어요. 링크 복사를 써 주세요.'); }
  });
}
document.addEventListener('click', function (e) {
  var b = e.target.closest('[data-share-url]');
  if (!b) return;
  e.preventDefault();
  rmShare({title: b.dataset.shareTitle, desc: b.dataset.shareDesc, url: b.dataset.shareUrl,
           text: b.dataset.shareText, image: b.dataset.shareImage, imageName: b.dataset.shareImageName});
});

// ---------- 장보기 목록: 체크(샀어요 → 보유 재료) · 빼기 · 복사 · 공유 ----------
(function () {
  var lists = document.querySelectorAll('[data-shop-list]');
  if (!lists.length && !document.querySelector('[data-shop-copy]')) return;
  function post(form) {
    return fetch(form.action, {method: 'POST', body: new FormData(form), headers: {'Accept': 'application/json'}, credentials: 'same-origin'})
      .then(function (r) { if (!r.ok) throw new Error(r.status); return r.json(); });
  }
  document.addEventListener('submit', function (e) {
    var form = e.target;
    if (!window.fetch || !(form.matches('[data-shop-toggle]') || form.matches('[data-shop-delete]'))) return;
    e.preventDefault();
    var li = form.closest('[data-shop-item]');
    post(form).then(function (data) {
      if (form.matches('[data-shop-delete]')) { li.remove(); return; }
      li.classList.toggle('is-done', data.checked);
      form.querySelector('button').setAttribute('aria-checked', String(data.checked));
      var left = document.querySelector('[data-shop-left]');
      if (left) left.textContent = data.left;
      window.rmToast(data.message);
    }).catch(function () { form.submit(); });
  });
  function listText(onlyTodo) {
    var lines = [];
    document.querySelectorAll('[data-shop-item]').forEach(function (li) {
      var done = li.classList.contains('is-done');
      if (onlyTodo && done) return;
      var d = li.dataset;
      lines.push((done ? '☑ ' : '□ ') + d.name + (d.amount ? ' ' + d.amount : '') + (d.sources ? '  (' + d.sources + ')' : ''));
    });
    return lines.length ? '🛒 장보기 목록\n' + lines.join('\n') + '\n\n버무 · bumu.kr' : '';
  }
  document.querySelectorAll('[data-shop-copy]').forEach(function (b) {
    b.addEventListener('click', function () {
      var text = listText(b.dataset.shopCopy === 'todo');
      if (!text) { window.rmToast('복사할 재료가 없어요.'); return; }
      window.rmCopy(text);
      rmEvent('shop_copy');
    });
  });
  var shareBtn = document.querySelector('[data-shop-share]');
  if (shareBtn) shareBtn.addEventListener('click', function () {
    var text = listText(true);
    if (!text) { window.rmToast('보낼 재료가 없어요.'); return; }
    rmShare({title: '장보기 목록', desc: '체크 안 된 재료만 보내요.', text: text, textEvent: 'shop_copy'});
  });
})();

// ---------- AI 결과 화면: 재료·순서 탭(휴대폰) · 👍👎 평가 ----------
(function () {
  var body = document.querySelector('[data-result-tabs]');
  if (body) {
    body.setAttribute('data-show', 'ing');
    body.querySelectorAll('[data-tab]').forEach(function (b) {
      b.addEventListener('click', function () {
        body.setAttribute('data-show', b.dataset.tab);
        body.querySelectorAll('[data-tab]').forEach(function (x) { x.setAttribute('aria-selected', String(x === b)); });
      });
    });
  }
  document.querySelectorAll('form[data-vote]').forEach(function (form) {
    form.addEventListener('submit', function (e) {
      if (!window.fetch) return;
      e.preventDefault();
      fetch(form.action, {method: 'POST', body: new FormData(form), headers: {'Accept': 'application/json'}, credentials: 'same-origin'})
        .then(function (r) { if (!r.ok) throw new Error(r.status); return r.json(); })
        .then(function (data) {
          document.querySelectorAll('form[data-vote]').forEach(function (f) {
            f.querySelector('button').setAttribute('aria-pressed', String(Number(f.vote.value) === data.vote));
          });
          window.rmToast(data.message);
        }).catch(function () { form.submit(); });
    });
  });
})();

// 관리 통계 '최근 30일' 표: 줄 어디를 눌러도 그날 보기로 (키보드는 날짜 링크로)
document.addEventListener('click', function (e) {
  var tr = e.target.closest('.rm-day-rows tbody tr');
  if (!tr || e.target.closest('a') || (window.getSelection && String(window.getSelection()))) return;
  var a = tr.querySelector('a[href]');
  if (a) window.location.href = a.href;
});

// AI 결과 화면: 요리 이름을 그 자리에서 바꾸기 (바꾼 이름은 '내 레시피로 저장'·'수정 후 저장'에 함께 간다)
(function () {
  var row = document.querySelector('[data-title-edit]');
  var field = document.querySelector('[data-title-field]');
  if (!row || !field) return;
  var text = row.querySelector('[data-title-text]');
  var open = row.querySelector('[data-title-open]');
  var input = field.querySelector('[data-title-input]');
  var link = document.querySelector('[data-title-link]');
  var before = input.value;
  function show(editing) {
    field.hidden = !editing;
    row.hidden = editing;  // 고치는 동안에는 입력칸만 (이름이 두 줄로 겹쳐 보이지 않게)
    if (editing) { before = input.value; input.focus(); input.select(); }
  }
  function done() {
    var v = input.value.replace(/\s+/g, ' ').trim();
    if (!v) v = input.dataset.original;
    input.value = v;
    text.textContent = v;
    document.title = document.title.replace(before, v);
    if (link) {
      var u = new URL(link.href, window.location.href);
      if (v === input.dataset.original) u.searchParams.delete('title'); else u.searchParams.set('title', v);
      link.href = u.pathname + u.search;
    }
    show(false);
    open.focus();
    if (v !== before && window.rmToast) window.rmToast('이름을 바꿨어요. 저장할 때 이 이름으로 저장돼요.');
  }
  open.addEventListener('click', function () { show(true); });
  field.querySelector('[data-title-done]').addEventListener('click', done);
  input.addEventListener('keydown', function (e) {
    if (e.key === 'Enter') { e.preventDefault(); done(); }
    if (e.key === 'Escape') { input.value = before; show(false); open.focus(); }
  });
})();

// 레시피 등록·수정: 같은 이름의 레시피가 있으면 안내만 한다 (막지 않음)
(function () {
  var input = document.querySelector('[data-title-check]');
  var hint = document.getElementById('title-hint');
  if (!input || !hint || !window.fetch) return;
  var timer = null, last = '';
  function say(nodes) {
    hint.textContent = '';
    nodes.forEach(function (n) { hint.appendChild(typeof n === 'string' ? document.createTextNode(n) : n); });
    hint.hidden = !nodes.length;
  }
  function check() {
    var title = input.value.replace(/\s+/g, ' ').trim();
    if (title === last) return;
    last = title;
    if (title.replace(/\s/g, '').length < 2) { say([]); return; }
    var url = input.dataset.titleCheck + '?title=' + encodeURIComponent(title) + (input.dataset.recipeId ? '&id=' + input.dataset.recipeId : '');
    fetch(url, {headers: {'Accept': 'application/json'}, credentials: 'same-origin'})
      .then(function (r) { if (!r.ok) throw new Error(r.status); return r.json(); })
      .then(function (data) {
        if (title !== last) return;  // 그사이 이름을 또 바꿨으면 버린다
        var out = [];
        if (data.mine && data.mine.length) {
          var a = document.createElement('a');
          a.href = data.mine[0].url; a.textContent = data.mine[0].title; a.target = '_blank'; a.rel = 'noopener';
          out.push('이미 같은 이름으로 올린 레시피가 있어요: ', a, '. 다른 버전이라면 이름에 특징을 넣어 구분해 주세요.');
        } else if (data.same) {
          out.push('‘' + title + '’ 레시피가 이미 ' + data.same + '개 있어요. 특징(주재료·맛)을 이름에 넣으면 더 잘 보여요. 예: 된장찌개 → 차돌 된장찌개');
        }
        say(out);
      }).catch(function () { say([]); });
  }
  input.addEventListener('input', function () { clearTimeout(timer); timer = setTimeout(check, 400); });
  if (input.value) check();
})();

// 아직 열지 않은 기능(주간 믹스 챌린지): 누르면 이동하지 않고 '준비 중' 안내
document.addEventListener('click', function (e) {
  var a = e.target.closest('[data-soon]');
  if (!a) return;
  e.preventDefault();
  if (window.rmToast) window.rmToast('주간 믹스 챌린지는 준비 중이에요. 열리면 이 메뉴와 알림으로 알려 드릴게요.');
});

// 헤더 종: 누르면 작은 팝업으로 최근 알림 (전체보기는 새 탭). 열면 모두 읽음으로 바꾸고 숫자를 지운다.
(function () {
  var bell = document.querySelector('[data-bell]');
  var pop = document.getElementById('rm-bell-pop');
  if (!bell || !pop || !window.fetch) return;
  function close() { pop.hidden = true; bell.setAttribute('aria-expanded', 'false'); }
  function markRead() {
    var meta = document.querySelector('meta[name="csrf-token"]');
    if (!bell.classList.contains('has-new') || !meta) return;
    fetch(bell.dataset.bellRead, {method: 'POST', credentials: 'same-origin', headers: {'Accept': 'application/json', 'X-CSRFToken': meta.content}})
      .then(function (r) {
        if (!r.ok) return;
        bell.classList.remove('has-new');
        var c = bell.querySelector('.rm-bell-count'); if (c) c.remove();
        bell.setAttribute('aria-label', '알림');
      }).catch(function () {});
  }
  bell.addEventListener('click', function (e) {
    e.preventDefault();
    if (!pop.hidden) { close(); return; }
    pop.innerHTML = '<p class="rm-peek-empty">불러오는 중…</p>';
    pop.hidden = false;
    bell.setAttribute('aria-expanded', 'true');
    fetch(bell.dataset.bell, {credentials: 'same-origin', headers: {'Accept': 'text/html'}})
      .then(function (r) { if (!r.ok) throw new Error(r.status); return r.text(); })
      .then(function (html) { pop.innerHTML = html; markRead(); var first = pop.querySelector('a'); if (first) first.focus({preventScroll: true}); })
      .catch(function () { window.location.href = bell.href; });  // 못 불러오면 알림 화면으로
  });
  document.addEventListener('click', function (e) { if (!pop.hidden && !e.target.closest('.rm-bell-wrap')) close(); });
  document.addEventListener('keydown', function (e) { if (e.key === 'Escape' && !pop.hidden) { close(); bell.focus(); } });
})();

// ---------- 방문 통계: 화면이 브라우저에서 실제로 열렸을 때만 한 번 알린다 ----------
// 페이지만 내려받고 화면을 띄우지 않는 로봇·수집기는 이 신호를 보내지 않아 방문자에서 빠진다.
(function () {
  if (!document.body || !document.body.hasAttribute('data-hit') || navigator.webdriver || !window.fetch) return;
  var body = new URLSearchParams({p: location.pathname + location.search, r: document.referrer || ''});
  fetch('/stats/hit', {method: 'POST', body: body, credentials: 'same-origin', keepalive: true}).catch(function () {});
})();

// ---------- 첫 화면 버튼별로 몇 번 눌렸는지 (data-track="이름") ----------
document.addEventListener('click', function (e) {
  var el = e.target.closest && e.target.closest('[data-track]');
  if (el) rmEvent(el.getAttribute('data-track'));
});
