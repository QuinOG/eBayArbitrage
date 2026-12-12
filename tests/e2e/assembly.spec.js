const {test,expect}=require('@playwright/test');

test('DDR4 sample supports comparison without touching inventory', async ({page})=>{
  const writes=[];
  page.on('request',r=>{if(r.method()!=='GET')writes.push(r.url())});
  await page.goto('/assembly');
  await expect(page.locator('.total')).toContainText('+$145');
  await expect(page.locator('[data-open=ram]')).toContainText('Owned');
  await page.locator('[data-open=list3]').click();
  await page.getByText('Use in this build').click();
  await expect(page.locator('[data-open=gpu]')).toContainText('RX 6700 XT');
  await expect(page.locator('.total')).toContainText('+$129');
  await page.locator('[data-edit]').click();
  await page.locator('#sale').fill('600');
  await page.getByText('Update estimates').click();
  await expect(page.locator('.total')).toContainText('+$79');
  await page.locator('#threshold').selectOption('20');
  await expect(page.locator('[data-open=mobo]')).toContainText('Needed');
  await expect(page.locator('.total')).toContainText('Missing parts');
  await page.locator('#refresh').click();
  await expect(page.locator('.total')).toContainText('+$145');
  await page.locator('#filter').selectOption('cpu');
  await page.getByText('Ryzen 5 7600').click();
  await expect(page.locator('.inspect')).toContainText('cannot use the owned DDR4');
  expect(writes).toEqual([]);
});

test('switching to live separates sample and cached rows', async ({page})=>{
  await page.goto('/assembly');
  await page.locator('#mode').selectOption('live');
  await expect(page.getByText('Scan now')).toBeEnabled();
  await expect(page.locator('#results')).not.toContainText('Sample listing');
  await expect(page.locator('#results')).not.toContainText('+$145');
  await page.locator('#mode').selectOption('sample');
  await expect(page.locator('.total')).toContainText('+$145');
  for(const width of [1440,1024,768,390,320]){
    await page.setViewportSize({width,height:850});
    expect(await page.evaluate(()=>document.documentElement.scrollWidth)).toBeLessThanOrEqual(width);
  }
});

test('live scanner shows monitoring state and keeps filters on automatic updates', async ({page})=>{
  await page.clock.install();
  let reads=0;
  await page.route('**/api/assembly?*',route=>{
    reads++;
    return route.fulfill({json:{
      feed:{message:''}, monitoring:{status:reads===1?'never_ran':'ok'},
      diagnostics:{scanned:13},scanned_at:1797000000,pricing:{credible:0},listings:[],
      plan:null,errors:[]
    }});
  });
  await page.goto('/assembly');
  await page.locator('#mode').selectOption('live');
  await expect(page.locator('#message')).toContainText('Monitoring not started');
  await expect(page.locator('#message')).toContainText('Recent sold prices needed');
  await page.locator('#filter').selectOption('gpu');
  await page.clock.fastForward(121000);
  await expect(page.locator('#message')).toContainText('Monitoring active');
  await expect(page.locator('#filter')).toHaveValue('gpu');
  await expect(page.locator('#message')).toContainText('13 scanned');
});

test('the live scanner updates evidence and purchase links for the selected part',async({page})=>{
  const listing=(id,part,variant,price)=>({
    item_id:id,title:variant+' tested',listing_url:'https://www.ebay.com/itm/'+id,
    deal_decision:{eligible:true,part,variant,delivered_cents:price,market_cents:20000,
      sample_count:14,expires_at:new Date(Date.now()+600000).toISOString()}
  });
  await page.route('**/api/assembly?*',route=>route.fulfill({json:{
    plan:null,monitoring:{status:'ok'},pricing:{credible:2},errors:[],
    listings:[listing('111','gpu','RX 6700 XT',16000),listing('222','cpu','Ryzen 7 5700X',14000)]
  }}));
  await page.goto('/scanner');
  await expect(page.locator('#mode')).toHaveValue('live');
  await expect(page.locator('.inspect h2')).toHaveText('RX 6700 XT');
  await page.locator('[data-id="222"]').click();
  await expect(page.locator('.inspect h2')).toHaveText('Ryzen 7 5700X');
  await expect(page.locator('.proof')).toContainText('Ryzen 7 5700X tested');
  await expect(page.getByRole('link',{name:'View on eBay'})).toHaveAttribute('href','https://www.ebay.com/itm/222');
  await page.locator('#order').selectOption('price');
  await expect(page.locator('button.scan-row').first()).toContainText('Ryzen 7');
  await page.locator('#filter').selectOption('gpu');
  await expect(page.locator('button.scan-row')).toHaveCount(1);
  await expect(page.locator('.total')).toContainText('$40');
});

test('shared navigation stays accessible at desktop and phone widths',async({page})=>{
  for(const [path,label] of [['/scanner','Scanner'],['/inventory','Inventory'],['/','Deal desk'],['/evaluate','Evaluator'],['/scanner/advanced','Scanner']]){
    await page.goto(path);
    const nav=page.getByRole('navigation',{name:'Main navigation'});
    await expect(nav.locator('[aria-current=page]')).toHaveText(label);
    for(const width of [1366,960,390,320]){
      await page.setViewportSize({width,height:844});
      await expect(nav.getByRole('link',{name:'Evaluator'})).toBeInViewport();
      expect(await page.evaluate(()=>document.documentElement.scrollWidth),path+' at '+width).toBeLessThanOrEqual(width);
    }
  }
});
