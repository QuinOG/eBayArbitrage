const {test,expect,reviewListing}=require('./fixtures');
const KEY='pc-deal-desk-v1';

test('saving after corrupt storage preserves the unreadable original in a recovery copy',async({page})=>{
  await page.addInitScript(k=>localStorage.setItem(k,'{not json'),KEY);
  await page.goto('/');
  await reviewListing(page,{kind:'gpu',title:'RTX 3060 12GB',price:200});
  await page.locator('#save-deal').click();
  const state=await page.evaluate(k=>({saved:JSON.parse(localStorage.getItem(k)),
    recovery:Object.keys(localStorage).filter(x=>x.startsWith(k+'-recovery-')).map(x=>localStorage.getItem(x))}),KEY);
  expect(state.recovery).toContain('{not json');
  expect(state.saved).toHaveLength(1);
});

test('unknown scanner shipping stays unknown until the buyer enters a cost',async({page})=>{
  await page.addInitScript(()=>sessionStorage.setItem('pc-deal-desk-import',JSON.stringify({
    search:'GPU',title:'RTX 3060 12GB',price:200,shipping:0,shipping_unknown:true,
    description:[],specifics:[],condition:'Used',listing_url:'https://www.ebay.com/itm/226000000001'})));
  await page.goto('/');
  await expect(page.locator('#workspace')).toBeVisible();
  await expect(page.locator('#shipping')).toHaveValue('');
  await expect(page.locator('#part-evidence')).toContainText('did not return a shipping cost');
  await page.getByRole('tab',{name:'2. Costs & offer'}).click();
  await page.locator('#budget').fill('220');
  await expect(page.locator('#next-action')).toHaveText('Complete the costs');
  await expect(page.locator('#max-offer')).toHaveText('—');
  await expect(page.locator('#money-error')).toContainText('shipping');
  await page.locator('#shipping').fill('0');
  await expect(page.locator('#max-offer')).toHaveText('$204.65');
});

test('theme preference persists across scanner and desk navigation',async({page})=>{
  await page.goto('/scanner/advanced');
  await expect(page.locator('#coverage')).toContainText('search complete');
  await expect(page.locator('#min_discount')).toHaveValue('10');
  await expect(page.locator('#sort_by')).toHaveValue('match');
  await expect(page.locator('#search-filters input[value="Combo"]')).toBeChecked();
  await expect(page.locator('html')).toHaveAttribute('data-theme','light');
  await page.getByRole('button',{name:'Switch to dark'}).click();
  await page.reload();
  await page.getByRole('button',{name:'Switch to light'}).click();
  await page.goto('/');
  await expect(page.locator('html')).toHaveAttribute('data-theme','light');
  await page.getByRole('button',{name:'Switch to dark'}).click();
  await expect(page.locator('html')).not.toHaveAttribute('data-theme','light');
});

test('saved analysis from older extraction rules must be reviewed before using an offer',async({page})=>{
  await page.goto('/');
  await page.getByRole('button',{name:'Load used GPU'}).click();
  await expect(page.locator('#workspace')).toBeVisible();
  await page.locator('#save-deal').click();
  await page.evaluate(k=>{
    const deals=JSON.parse(localStorage.getItem(k));
    delete deals[0].analysis.evidence_version;
    localStorage.setItem(k,JSON.stringify(deals));
  },KEY);
  await page.reload();
  await page.locator('.saved-card [data-load]').click();
  await expect(page.locator('#budget')).toHaveValue('200');
  await expect(page.locator('#stale-warning')).toBeVisible();
  await page.getByRole('tab',{name:'2. Costs & offer'}).click();
  await expect(page.locator('#max-offer')).toHaveText('Review needed');
  await expect(page.locator('[data-copy="next-draft"]')).toBeDisabled();
});
