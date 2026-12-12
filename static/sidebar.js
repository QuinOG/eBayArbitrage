// The same build list is available from every workspace.
(() => {
  const list = document.getElementById('saved-builds');
  const demo = [
    {name:'AM4 Budget',parts:'6 parts',total_cost:420},
    {name:'1440p build',parts:'7 parts',total_cost:780}
  ];
  let request = 0;
  async function displayBuilds(sample) {
    const id = ++request;
    let builds = demo;
    if (!sample) {
      try {
        const response = await fetch('/api/builds');
        if (!response.ok) throw Error();
        builds = (await response.json()).builds.filter(b => b.status !== 'sold');
      } catch {
        if(id === request) list.textContent = 'Builds unavailable';
        return;
      }
    }
    if(id !== request) return;
    list.replaceChildren();
    for (const [i, b] of builds.entries()) {
      const a = document.createElement('a');
      a.href = sample ? '#build-plan' : '/inventory#ledger';
      a.className = 'saved-build';
      const art = document.createElement('i');
      art.className = 'tower tower-' + (i%2);
      const label = document.createElement('span');
      label.textContent = b.name;
      const sub = document.createElement('small');
      sub.textContent = [sample ? b.parts : b.status, b.total_cost == null ? '' : '$'+Number(b.total_cost).toLocaleString('en-US')].filter(Boolean).join(' · ');
      label.append(sub);
      a.append(art,label);
      if(sample) a.onclick = e => {
        e.preventDefault();
        document.dispatchEvent(new CustomEvent('sample-build',{detail:i}));
      };
      list.append(a);
    }
    if(!builds.length) {
      const a = document.createElement('a');
      a.href = '/inventory#builds';
      a.textContent = 'View suggested builds';
      list.append(a);
    }
  }
  displayBuilds(location.pathname === '/assembly');
  document.addEventListener('build-source', e=>displayBuilds(e.detail));
  window.addEventListener('hashchange',()=>{
    if(location.pathname==='/inventory' && ['#builds','#ledger'].includes(location.hash))
      document.getElementById('tab-'+location.hash.slice(1))?.click();
  });
})();
