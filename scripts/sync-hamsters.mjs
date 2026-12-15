import {readFile, writeFile} from 'node:fs/promises';
import {resolve} from 'node:path';
import {pathToFileURL} from 'node:url';

const sources = [
  {id:'rollercoin-calculator', url:'https://rollercoincalculator.app/en/hamsters', title:'RollerCoin Calculator', heading:/\bAll hamsters\b/i,
   group:/\b(\d{1,2})\.\s*Generation\s+(\d{1,3})\s+hamsters\b/gi},
  {id:'minaryganar-hamsters', url:'https://minaryganar.com/rollercoin/hamsters/?lang=en', title:'Minar y Ganar', heading:/\bHamster List\b/i,
   group:/\b(\d{1,2})(?:ST|ND|RD|TH)\s+GENERATION\s+HAMSTERS\s+(\d{1,3})\b/gi},
];
const normalize = name => name.normalize('NFKD').toLowerCase().replace(/[^a-z0-9]/g,'');
const statKeys = ['health','strength','luck'];
const same = (a,b) => a.generation===b.generation && statKeys.every(key=>a.base_stats?.[key]===b.base_stats?.[key]);
const card = /(?:Health\s*:?\s*)+(\d{1,3})\s*(?:Strength\s*:?\s*)+(\d{1,3})\s*(?:Luck\s*:?\s*)+(\d{1,3})/gi;

export function parseCatalog(source, text) {
  const start = text.search(source.heading);
  if (start < 0) throw Error('Không tìm thấy đầu mục danh sách.');
  const section = text.slice(start);
  const groups = [...section.matchAll(source.group)];
  const result = new Map();
  const generations = new Set();
  for (const [index, group] of groups.entries()) {
    const generation = Number(group[1]);
    const expected = Number(group[2]);
    if (generations.has(generation) || !expected) throw Error('Nhóm thế hệ bị trùng hoặc rỗng.');
    generations.add(generation);
    const sectionStart = group.index + group[0].length;
    const body = section.slice(sectionStart,groups[index+1]?.index);
    let cursor = 0;
    let count = 0;
    for (const match of body.matchAll(card)) {
      const name = body.slice(cursor,match.index).trim().replace(/\s+\d{1,2}\.\s*Generation$/i,'').trim();
      const id = normalize(name);
      if (!id || name.length > 70 || !/^[\p{L}\p{N}\p{M} .’'_-]+$/u.test(name) || result.has(id)) {
        throw Error('Không tách được chính xác tên trong một thẻ Hamster.');
      }
      const [health,strength,luck] = match.slice(1).map(Number);
      if ([health,strength,luck].some(stat=>stat>100)) throw Error('Chỉ số nằm ngoài phạm vi đã biết.');
      result.set(id,{name,generation,base_stats:{health,strength,luck,sum:health+strength+luck}});
      cursor = match.index+match[0].length;
      count++;
    }
    if (count !== expected) throw Error(`Thế hệ ${generation}: đọc ${count}/${expected} bản ghi.`);
  }
  if (result.size < 30 || result.size > 1000) throw Error('Danh sách đọc được nằm ngoài kích thước dự kiến.');
  return result;
}

export function mergeCatalog(catalog, snapshots) {
  const ids = new Set(catalog.hamsters.map(item=>item.id));
  const byName = new Map(catalog.hamsters.map(item=>[normalize(item.name),item]));
  const candidates = new Map();
  const changes = [];
  const conflicts = [];
  for (const [id, rows] of snapshots) {
    for (const [key, row] of rows) {
      if (!candidates.has(key)) candidates.set(key,[]);
      candidates.get(key).push({source:id,row});
    }
  }
  for (const [key, records] of candidates) {
    const {row} = records[0];
    const known = byName.get(key);
    if (!records.every(candidate=>same(row,candidate.row))) {
      conflicts.push(row.name+' (hai nguồn khác nhau)');
      continue;
    }
    const sourceIds = records.map(record=>record.source);
    if (!known) {
      const id = ids.has(key) ? 'auto_'+key : key;
      if (ids.has(id)) {
        conflicts.push(row.name+' (trùng ID)');
        continue;
      }
      catalog.hamsters.push({...row,id,abilities:[],ultimate:null,record_status:'automatic_public_base_stats',
        base_stats_verified_source_ids:sourceIds});
      ids.add(id);
      changes.push('+ '+row.name);
    } else if (!same(known,row)) {
      if (records.length !== sources.length || known.record_status === 'verified_from_official_announcement') {
        conflicts.push(row.name+' (chưa đủ cơ sở thay chỉ số đã lưu)');
        continue;
      }
      known.generation = row.generation;
      known.base_stats = row.base_stats;
      known.base_stats_verified_source_ids = sourceIds;
      changes.push('~ '+row.name);
    }
  }
  if (changes.length) {
    for (const source of sources) {
      if (!(catalog.sources ??= []).some(item=>item.id===source.id))
        catalog.sources.push({id:source.id,kind:'community_hamster_catalog',title:source.title,url:source.url});
    }
  }
  return {changes,conflicts};
}

async function fetchSnapshot(browser,source) {
  const page = await browser.newPage({locale:'en-US'});
  try {
    const response = await page.goto(source.url,{waitUntil:'domcontentloaded',timeout:35000});
    if (!response?.ok()) throw Error('HTTP '+response?.status());
    await page.getByText(source.heading).first().waitFor({state:'visible',timeout:20000});
    const text = await page.evaluate(()=>{
      // Add the accessible stat labels to icon-only cards before reading the rendered text.
      for (const image of document.querySelectorAll('img[alt]')) {
        if (!/^(Health|Strength|Luck)$/i.test(image.alt.trim())) continue;
        const label = document.createElement('span');
        label.textContent = ' '+image.alt.trim()+' ';
        image.after(label);
      }
      return document.body.innerText.replace(/\s+/g,' ').trim();
    });
    return parseCatalog(source,text);
  } finally {
    await page.close();
  }
}

async function main() {
  const filename = process.argv[2] ?? 'hamsters.json';
  const catalog = JSON.parse(await readFile(filename,'utf8'));
  if (!Array.isArray(catalog.hamsters) || !Array.isArray(catalog.sets)) throw Error('File catalog không hợp lệ.');
  if (catalog.source_policy !== 'public_web_catalogs_only') {
    throw Error('Cần cài hamsters.json từ cùng gói để đồng bộ danh mục chỉ dùng nguồn công khai.');
  }
  const {chromium} = await import('playwright');
  const browser = await chromium.launch({headless:true});
  const snapshots = new Map();
  try {
    const results = await Promise.allSettled(sources.map(source=>fetchSnapshot(browser,source)));
    for (const [i,result] of results.entries()) {
      const {id,title} = sources[i];
      if (result.status==='fulfilled') {
        snapshots.set(id,result.value);
        console.log(title+': '+result.value.size+' hamster');
      } else console.warn(title+': '+result.reason.message);
    }
  } finally {
    await browser.close();
  }
  if (!snapshots.size) throw Error('Cả hai nguồn đều chưa đọc được. Giữ danh mục hiện tại.');
  const {changes,conflicts} = mergeCatalog(catalog,snapshots);
  for (const note of conflicts) console.warn(note);
  for (const note of changes) console.log(note);
  if (changes.length) await writeFile(filename,JSON.stringify(catalog,null,2)+'\n');
  console.log(`Thay đổi: ${changes.length}. Cần đối chiếu: ${conflicts.length}.`);
  if (process.env.GITHUB_STEP_SUMMARY) {
    await writeFile(process.env.GITHUB_STEP_SUMMARY,
      `### Hamsters\n\nThay đổi: ${changes.length}. Cần đối chiếu: ${conflicts.length}.\n\n`+
      [...changes,...conflicts].slice(0,50).map(note=>'- '+note).join('\n')+'\n',{flag:'a'});
  }
}

if (process.argv[1] && import.meta.url===pathToFileURL(resolve(process.argv[1])).href) {
  main().catch(error=>{
    console.error(error.message);
    process.exitCode=1;
  });
}

export {sources};
