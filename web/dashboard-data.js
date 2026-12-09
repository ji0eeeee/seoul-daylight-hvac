'use strict';

window.dashboardData = (() => {
  const pending = new Map();
  const cacheLimit = 12;

  async function load(path) {
    const response = await fetch(path);
    if (!response.ok) throw new Error(`데이터 요청 실패 (HTTP ${response.status})`);
    return response.json();
  }

  function profile(summary, caseId) {
    const file = summary.profile_files[caseId];
    if (!file) return Promise.reject(new Error('해당 설계의 상세 데이터가 없습니다.'));
    const path = 'data/' + file;
    const cached = pending.get(path);
    pending.delete(path);
    const request = cached || load(path).then(payload => {
      if (payload.case_id !== caseId) throw new Error('설계 상세 데이터가 일치하지 않습니다.');
      return payload;
    }).catch(error => {
      if (pending.get(path) === request) pending.delete(path);
      throw error;
    });
    pending.set(path, request);
    if (pending.size > cacheLimit) pending.delete(pending.keys().next().value);
    return request;
  }

  function whenNear(ids, callback) {
    const targets = ids.map(id => document.getElementById(id)).filter(Boolean);
    let started = false;
    let observer;
    function start() {
      if (started) return;
      started = true;
      observer?.disconnect();
      window.removeEventListener('hashchange', followHash);
      callback();
    }
    function followHash() {
      const target = document.getElementById(location.hash.slice(1));
      if (target && targets.some(section => section.contains(target))) start();
    }
    if (!('IntersectionObserver' in window)) {
      start();
    } else {
      observer = new IntersectionObserver(entries => {
        if (entries.some(entry => entry.isIntersecting)) start();
      }, {rootMargin: '120px'});
      for (const target of targets) observer.observe(target);
      window.addEventListener('hashchange', followHash);
      followHash();
    }
    return start;
  }

  return {load, profile, whenNear};
})();
