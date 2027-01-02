const assert=require('node:assert/strict');
const parser=require('./extension/parser.js');
const now=new Date('2026-12-31T14:06:00+01:00');
const row=(name,price,hi,lo,pct,vol,time)=>[{name},price,hi,lo,pct,vol,'',time];
const visible=[
 row('Santander','10,7800','10,7850','10,7050','-0,17%','7,31M','14:05:35'),
 row('Repsol','29,450','29,500','29,195','+1,73%','1,37M','14:05:32'),
 row('Indra','72,300','72,710','72,130','-0,44%','334,21K','14:04:50')
];
function fixture(rows){
 const headers=['','Nombre','Último','Máximo','Mínimo','% Var.','Vol.','Al alza','Fecha/Hora'].map(innerText=>({innerText}));
 const trs=rows.map(r=>({querySelectorAll:()=>[{innerText:''},...r.map((v,i)=>i===0?{querySelector:()=>({innerText:v.name})}:{innerText:v})]}));
 const table={querySelectorAll:q=>q.startsWith('thead')?headers:trs};
 return {querySelectorAll:()=>[table]};
}
let quotes=parser.readTable(fixture(visible),now);
assert.equal(quotes.length,3);assert.equal(quotes[0].price,10.78);assert.equal(quotes[0].volume,7310000);assert.equal(quotes[0].ticker,'SAN');assert.equal(quotes[0].timestamp,'2026-12-31T14:05:35+01:00');assert.equal(quotes[2].volume,334210);
assert.equal(parser.parseRow(row('Unknown','1','2','1','0','1K','14:00:00'),now),null);
assert.equal(parser.readTable(fixture(visible),new Date('2026-12-31T18:00:00+01:00')).length,0);
assert.equal(parser.readTable(fixture(visible),new Date('2026-12-31T14:40:00+01:00')).length,0);
if(process.argv[2]==='--json')process.stdout.write(JSON.stringify({source:'investing-browser',quotes}));else console.log('Parser: 7 comprobaciones superadas (capturas de precios observados, reloj controlado).');

const usNow=new Date('2026-12-31T18:56:22+01:00');
const usNames=['Boeing','Chevron','Caterpillar','Microsoft','Walt Disney','Cisco','Goldman Sachs','JPMorgan','Coca-Cola','McDonald’s','Merck&Co','3M','Alphabet A','Apple','Amazon.com','Amgen','NVIDIA','Sherwin-Williams','Walmart','Home Depot','IBM','The Travelers','J&J','American Express','Honeywell','Salesforce Inc','Visa A','UnitedHealth','Nike','P&G'];
const us=parser.readTable(fixture(usNames.map(n=>row(n,'157,95','160,00','150,00','-0,20%','3,20M','18:56:13'))),usNow,'dow');
assert.equal(us.length,30);
assert.equal(new Set(us.map(q=>q.ticker)).size,30);
assert.equal(us.find(q=>q.ticker==='NVDA').currency,'USD');
assert.equal(us[0].price,157.95);
assert.equal(parser.readTable(fixture(usNames.map(n=>row(n,'157,95','160,00','150,00','-0,20%','3,20M','18:56:13'))),usNow,'ibex').length,0);
assert.equal(parser.readTable(fixture(usNames.map(n=>row(n,'157,95','160,00','150,00','-0,20%','3,20M','18:56:13'))),new Date('2026-12-31T23:00:00+01:00'),'dow').length,0);
if(process.argv[2]!=='--json')console.log('USA: 30 componentes reconocidos, USD y separación de mercados comprobados.');
function plain(headers,rows){
 return {querySelectorAll:()=>[{querySelectorAll:q=>q.startsWith('thead')?headers.map(innerText=>({innerText})):rows.map(r=>({querySelectorAll:()=>r.map(innerText=>({innerText}))}))}]}
}
const at=new Date('2026-12-31T19:53:11+01:00');
const f=parser.readExtras(plain(['','Nombre','Vol. promedio (3m)','Cap. mercado','Ingresos','PER','Beta'],[['','ACS','385,71K','23.380M','54,36B','21,08','0,63']]),at,'ibex');
assert.equal(f[0].avgvol,385710);
const pf=parser.readExtras(plain(['','Nombre','Cap. mercado','Ingresos','Vol. promedio (3m)','BPA','PER','Beta','Dividendo','Rendimiento',''],[['','Apple','4,88T','478,83B','43,35M','8,98','37,41','1,09','1,08','0,32%',''],['','Microsoft','3,38T','346,45B','25,32M','19,1517','23,69','1,06','3,92','0,85%','']]),at);
assert.equal(pf[1].avgvol,25320000);
const pt=parser.readExtras(plain(['','Nombre','15 minutos','1 hora',''],[['','Microsoft','Venta fuerte','Venta fuerte','']]),at);
assert.equal(pt[0].technical['15m'],'Venta fuerte');
const open=parser.readExtras(plain(['Nombre','Símbolo','Último','Apertura','Máximo','Mínimo','Var.','% var.','Vol.','Fecha/Hora'],[['Microsoft','MSFT','455,16','461,75','462,60','452,97','-7,01','-1,52%','5,29M','19:53:10'],['Iberdrola','IBE','23,75','23,75','23,80','23,67','-0,070','-0,29%','3,76M','13:54:55']]),at);
assert.equal(open.length,1);assert.equal(open[0].open,461.75);
const c=parser.mergeExtras({},[...pf,...pt,...open]);
const enriched=parser.enrich([{ticker:'MSFT',timestamp:'2026-12-31T19:53:10+01:00',price:455.16}],c,at)[0];
assert.equal(enriched.open,461.75);assert.equal(enriched.avgvol,25320000);assert.equal(enriched.technical['1h'],'Venta fuerte');
assert.equal(parser.enrich([enriched],c,new Date('2027-01-01T10:00:00+01:00'))[0].open,461.75); // existing input not altered; actual quotes start bare
assert.equal(parser.enrich([{ticker:'MSFT',timestamp:'2027-01-01T19:53:10+01:00'}],c,new Date('2027-01-01T19:53:10+01:00'))[0].open,undefined);
assert.equal(parser.enrich([{ticker:'MSFT',timestamp:'2026-12-31T20:01:10+01:00'}],c,new Date('2026-12-31T20:01:10+01:00'))[0].technical,undefined);
console.log('Datos observados de cartera y componentes: apertura, volumen medio, técnico, sesión y caducidad verificados.');
const title='El jefe de IA de Microsoft advierte sobre riesgos de IA fuera de control y predice avances médicos en 2027';
const href='https://es.investing.com/news/stock-market-news/el-jefe-de-ia-de-microsoft-advierte-sobre-riesgos-de-ia-fuera-de-control-y-predice-avances-medicos-en-2027-3976393';
const a={href,innerText:title,querySelectorAll:()=>[]};
a.parentElement={innerText:title+'\nPor Investing.com - Hace 17 horas',querySelectorAll:()=>[a]};
let n=parser.readNews({querySelectorAll:()=>[a]},at);
assert.equal(n.length,1);assert.equal(n[0].ticker,'MSFT');assert.equal(n[0].session,'2026-12-31');
a.parentElement.innerText=title+'\nPor Investing.com - Hace 2 dias';
assert.equal(parser.readNews({querySelectorAll:()=>[a]},at).length,0);
console.log('Titulares: asociación explícita por empresa y exclusión de fechas no verificadas.');
