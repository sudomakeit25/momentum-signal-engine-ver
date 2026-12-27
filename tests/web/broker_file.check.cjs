// Checks the web's reading of a broker's file (frontend/src/lib/broker-file.ts) without a browser.
//   node broker_file.check.cjs <frontend dir>    (run by tests/test_web_my_trades.py)
// The files are made up, in the layouts the brokers use; what is expected of each was worked out by hand.
const assert = require("assert");
const { load, src } = require("./load.cjs")(process.argv[2]);
const bf = load(src("lib", "broker-file.ts"));
const NY = "America/New_York";
let n = 0;
const check = (name, fn) => { try { fn(); } catch (e) { console.error(`FAILED: ${name}`); throw e; } n += 1; };
const read = (text, zone = NY) => bf.readBrokerFile(text, zone);
/** A fill in one line: when, what, which way, how many, at which price, the fees ("?": the file does not say), and "opens" or "closes" where the file says it. */
const brief = (f) => [f.at.replace(".000Z", "Z"), f.symbol, f.side, f.shares, f.price, f.fees ?? "?", ...(f.opens === null ? [] : [f.opens ? "opens" : "closes"])].join(" ");
const lines = (text, zone) => read(text, zone).fills.map(brief);
const file = (head, ...rows) => [head, ...rows].join("\n");
const plainFile = (...rows) => file("Date,Symbol,Side,Quantity,Price", ...rows);
const EMPTY = "The headings were found, but no purchase or sale of a stock under them.";

const LAYOUTS = {
  "Robinhood: newest first, days only, line breaks inside quotes, an option, a deposit, a note": [`"Activity Date","Process Date","Settle Date","Instrument","Description","Trans Code","Quantity","Price","Amount"
"12/23/2026","12/23/2026","12/24/2026","CLSK","CleanSpark
CUSIP: 18452B209","Sell","100","$13.00","$1,300.00"
"12/22/2026","12/22/2026","12/23/2026","CLSK","CLSK 1/15/2027 Call $15.00","BTO","1","$0.50","($50.04)"
"12/22/2026","12/22/2026","12/22/2026","","ACH Deposit","ACH","","","$500.00"
"12/21/2026","12/21/2026","12/22/2026","CLSK","CleanSpark
CUSIP: 18452B209","Buy","100","$12.00","($1,200.00)"
"","","","","","","","",""
"","","","","","","","","","The data provided is for informational purposes only."
`, ["2026-12-21 CLSK buy 100 12 0", "2026-12-23 CLSK sell 100 13 0"], { option: 1 }],

  "Fidelity: headings after blank lines, the side in a sentence, a company called Best Buy": [`\uFEFF

Run Date,Action,Symbol,Description,Type,Quantity,Price ($),Commission ($),Fees ($),Accrued Interest ($),Amount ($),Cash Balance ($),Settlement Date
12/23/2026, YOU SOLD CLEANSPARK INC COM NEW (CLSK) (Cash), CLSK, CLEANSPARK INC COM NEW,Cash,-100,13,,0.03,,1299.97,5000,12/24/2026
12/22/2026, DIVIDEND RECEIVED BEST BUY CO INC (BBY) (Cash), BBY, BEST BUY CO INC,Cash,0.000,,,,,12.5,3700.03,
12/22/2026," YOU BOUGHT BEST BUY CO INC (BBY) (Cash)", BBY, BEST BUY CO INC,Cash,10,70,,,,-700,3700,12/23/2026
12/21/2026, YOU BOUGHT CLEANSPARK INC COM NEW (CLSK) (Cash), CLSK, CLEANSPARK INC COM NEW,Cash,100,12,,,,-1200,4400,12/22/2026
12/21/2026, YOU BOUGHT OPENING TRANSACTION CALL (CLSK) CLEANSPARK JAN 15 27 $15, -CLSK270115C15, CALL (CLSK),Cash,1,0.5,0.65,,,-50.65,4400,12/22/2026

"The data and information in this spreadsheet is provided to you solely for your use, 12/24/2026."
`, ["2026-12-21 CLSK buy 100 12 0", "2026-12-22 BBY buy 10 70 0", "2026-12-23 CLSK sell 100 13 0.03"], { other: 1, option: 1 }],

  "Schwab: the day it was traded, a short sale and its cover": [`"Date","Action","Symbol","Description","Quantity","Price","Fees & Comm","Amount"
"12/24/2026 as of 12/23/2026","Sell","CLSK","CLEANSPARK INC","100","$13.00","$0.04","$1,299.96"
"12/23/2026","Buy to Cover","MARA","MARA HOLDINGS","50","$18.00","","-$900.00"
"12/22/2026","Sell Short","MARA","MARA HOLDINGS","50","$20.00","","$1,000.00"
"12/21/2026","Buy","CLSK","CLEANSPARK INC","1,000","$12.00","","-$12,000.00"
"12/21/2026","Buy to Open","CLSK 01/15/2027 15.00 C","CALL CLEANSPARK","1","$0.50","$0.65","-$50.65"
`, ["2026-12-21 CLSK buy 1000 12 0", "2026-12-22 MARA sell 50 20 0 opens", "2026-12-23 MARA buy 50 18 0 closes", "2026-12-23 CLSK sell 100 13 0.04"], { option: 1 }],

  "Webull: the filled shares and price, the filled part of a cancelled order, times with their zone": [`Name,Symbol,Side,Status,Filled,Total Qty,Price,Avg Price,Time-in-Force,Placed Time,Filled Time
CleanSpark,CLSK,Sell,Filled,100,100,@13.00,13.01,DAY,12/21/2026 14:00:00 EST,12/21/2026 14:00:05 EST
CleanSpark,CLSK,Buy,Cancelled,0,100,@11.00,,DAY,12/21/2026 09:40:00 EST,
CleanSpark,CLSK,Buy,Cancelled,40,100,@12.00,12.00,DAY,12/21/2026 09:36:00 EST,12/21/2026 09:36:01 EST
CleanSpark,CLSK,Buy,Filled,60,60,@12.00,12.05,DAY,12/21/2026 09:35:00 EST,12/21/2026 09:35:01 EST
`, ["2026-12-21T14:35:01Z CLSK buy 60 12.05 ?", "2026-12-21T14:36:01Z CLSK buy 40 12 ?", "2026-12-21T19:00:05Z CLSK sell 100 13.01 ?"], { unfilled: 1 }],

  "Interactive Brokers' statement: orders without their parts and closed lots, sides from the sign, other sections and money left out": [`Statement,Data,Title,Activity Statement
Trades,Header,DataDiscriminator,Asset Category,Currency,Symbol,Date/Time,Quantity,T. Price,C. Price,Proceeds,Comm/Fee,Basis,Realized P/L,MTM P/L,Code
Trades,Data,Order,Stocks,USD,CLSK,"2026-12-21, 09:35:01",100,12,12.5,-1200,-1,1201,0,50,O
Trades,Data,Trade,Stocks,USD,CLSK,"2026-12-21, 09:35:01",60,12,12.5,-720,-0.6,,,,O
Trades,Data,Trade,Stocks,USD,CLSK,"2026-12-21, 09:35:01",40,12,12.5,-480,-0.4,,,,O
Trades,Data,Order,Stocks,USD,CLSK,"2026-12-21, 14:00:05",-100,13,12.5,1300,-1.03,-1201,97.97,50,C
Trades,Data,ClosedLot,Stocks,USD,CLSK,2026-12-21,100,12,,,,1201,97.97,,ST
Trades,SubTotal,,Stocks,USD,CLSK,,0,,,100,-2.03,0,97.97,100,
Trades,Data,Order,Stocks,USD,MARA,"2026-12-22, 10:00:00",-50,20,19,1000,-1,-999,0,50,O;P
Trades,Data,Order,Stocks,CAD,SHOP,"2026-12-22, 10:00:00",10,200,201,-2000,-1,2001,0,10,O
Trades,Header,DataDiscriminator,Asset Category,Currency,Symbol,Date/Time,Quantity,T. Price,,Proceeds,Comm in USD,,,MTM in USD,Code
Trades,Data,Order,Forex,USD,EUR.USD,"2026-12-22, 10:00:00",500,1.1,,-550,0,,,0,
Trades,Data,Order,Equity and Index Options,USD,CLSK 15JAN27 15 C,"2026-12-22, 10:00:00",1,0.5,,-50,0,,,0,O
Transfers,Header,Asset Category,Currency,Symbol,Date,Type,Direction,Xfer Company,Xfer Account,Qty,Transfer Price,Market Value,Realized P/L,Cash Amount,Code
Transfers,Data,Stocks,USD,MARA,2026-12-15,ACATS,In,--,1234,500,--,10000,0,0,
Open Positions,Header,DataDiscriminator,Asset Category,Currency,Symbol,Open,Quantity,Mult,Cost Price,Cost Basis,Close Price,Value,Unrealized P/L,Code
Open Positions,Data,Lot,Stocks,USD,MARA,"2026-12-15, 09:35:01",500,1,20,10000,20.5,10250,250,
`, ["2026-12-21T14:35:01Z CLSK buy 100 12 1 opens", "2026-12-21T19:00:05Z CLSK sell 100 13 1.03 closes", "2026-12-22T15:00:00Z MARA sell 50 20 1 opens"], { "not a stock": 2, option: 1 }],

  "Interactive Brokers' query: O and C in a column of their own, and the lots an execution closed": [`"ClientAccountID","CurrencyPrimary","AssetClass","Symbol","DateTime","TradeDate","Quantity","TradePrice","Proceeds","IBCommission","NetCash","Open/CloseIndicator","Buy/Sell","LevelOfDetail"
"U1234567","USD","STK","MARA","20261221;093501","20261221","-100","20","2000","-1","1999","O","SELL","EXECUTION"
"U1234567","USD","STK","MARA","20261221;100001","20261221","100","18","-1800","-1","-1801","C","BUY","EXECUTION"
"U1234567","USD","STK","MARA","20261221;093501","20261221","100","20","","","","","BUY","CLOSED_LOT"
`, ["2026-12-21T14:35:01Z MARA sell 100 20 1 opens", "2026-12-21T15:00:01Z MARA buy 100 18 1 closes"], {}],

  "thinkorswim: the trades among the other sections, in the time of Chicago": [`Account Statement for 12345678SCHW (Individual) since 12/1/26 through 12/24/26

Cash Balance
DATE,TIME,TYPE,REF #,DESCRIPTION,Misc Fees,Commissions & Fees,AMOUNT,BALANCE
12/21/26,08:35:01,TRD,="1234567890",BOT +100 CLSK @12.00,,,"-1,200.00","3,800.00"

Account Order History
Notes,,Time Placed,Spread,Side,Qty,Pos Effect,Symbol,Exp,Strike,Type,PRICE,,TIF,Status
,,12/21/26 08:34:00,STOCK,BUY,+100,TO OPEN,CLSK,,,STOCK,12.00,LMT,DAY,FILLED
,,12/21/26 08:20:00,STOCK,BUY,+100,TO OPEN,CLSK,,,STOCK,11.00,LMT,DAY,CANCELED

Account Trade History
,Exec Time,Spread,Side,Qty,Pos Effect,Symbol,Exp,Strike,Type,Price,Net Price,Order Type
,12/21/26 13:00:05,STOCK,SELL,-60,TO CLOSE,CLSK,,,STOCK,13.00,13.00,LMT
,12/21/26 13:00:05,STOCK,SELL,-40,TO CLOSE,CLSK,,,STOCK,13.00,13.00,LMT
,12/21/26 08:35:01,STOCK,BUY,+100,TO OPEN,CLSK,,,STOCK,12.00,12.00,LMT
,12/21/26 08:36:01,SINGLE,BUY,+1,TO OPEN,CLSK,15 JAN 27,15,CALL,.50,.50,LMT

Equities
Symbol,Description,Qty,Trade Price,Mark,Mark Value
TQQQ,PROSHARES ULTRAPRO QQQ 3X,+10,80.00,81.00,$810.00
`, ["2026-12-21T14:35:01Z CLSK buy 100 12 ? opens", "2026-12-21T19:00:05Z CLSK sell 40 13 ? closes", "2026-12-21T19:00:05Z CLSK sell 60 13 ? closes"], { option: 1 }, "America/Chicago"],

  "TD Ameritrade: the side only in a sentence, an end mark": [`DATE,TRANSACTION ID,DESCRIPTION,QUANTITY,SYMBOL,PRICE,COMMISSION,AMOUNT,REG FEE,SHORT-TERM RDM FEE,FUND REDEMPTION FEE, DEFERRED SALES CHARGE
12/21/2026,31234567890,Bought 100 CLSK @ 12.00,100,CLSK,12.00,0.00,-1200.00,,,,
12/22/2026,31234567891,Sold 100 CLSK @ 13.00,100,CLSK,13.00,6.95,1293.02,0.03,,,
***END OF FILE***
`, ["2026-12-21 CLSK buy 100 12 0", "2026-12-22 CLSK sell 100 13 6.98"], {}],

  "E*TRADE, the newer layout": [`All Transactions Activity Types

Account Activity for Individual Brokerage -1234 from Last 90 Days

Activity/Trade Date,Transaction Date,Settlement Date,Activity Type,Description,Symbol,Cusip,Quantity #,Price $,Amount $,Commission,Category,Note
12/23/26,12/23/26,12/24/26,Bought To Cover,MARA HOLDINGS INC,MARA,565788106,50.0,18.0,-900.0,0.0,--,--
12/22/26,12/22/26,12/23/26,Sold Short,MARA HOLDINGS INC,MARA,565788106,-50.0,20.0,999.98,0.0,--,--
12/22/26,12/22/26,12/22/26,Qualified Dividend,BEST BUY CO INC,BBY,086516101,0.0,0.0,12.5,0.0,--,--
12/21/26,12/21/26,12/22/26,Bought,CLEANSPARK INC,CLSK,18452B209,100.0,12.0,-1200.0,0.0,--,--
`, ["2026-12-21 CLSK buy 100 12 0", "2026-12-22 MARA sell 50 20 0.02 opens", "2026-12-23 MARA buy 50 18 0 closes"], { other: 1 }],

  "E*TRADE, the older layout": [`For Account:,#####1234

TransactionDate,TransactionType,SecurityType,Symbol,Quantity,Amount,Price,Commission,Description
12/22/26,Sold,EQ,CLSK,-100,1299.97,13,0,CLEANSPARK INC
12/21/26,Bought,EQ,CLSK,100,-1200,12,0,CLEANSPARK INC
12/21/26,Bought To Open,OPTN,CLSK Jan 15 '27 $15 Call,1,-50.65,0.5,0.65,CLSK Jan 15 '27 $15 Call
`, ["2026-12-21 CLSK buy 100 12 0", "2026-12-22 CLSK sell 100 13 0.03"], { option: 1 }],

  "tastytrade: what was paid as a minus, a reverse split booked as a sale and a purchase": [`Date,Type,Sub Type,Action,Symbol,Instrument Type,Description,Value,Quantity,Average Price,Commissions,Fees,Multiplier,Order #,Total,Currency
2026-12-18T09:35:01-0500,Trade,Sell to Close,SELL_TO_CLOSE,EZGO,Equity,Sold 10 EZGO @ 40.00,400.00,10,40.00,0.00,-0.01,,1003,399.99,USD
2026-12-10T08:00:00-0500,Receive Deliver,Reverse Split,BUY_TO_OPEN,EZGO,Equity,Reverse split: Open 10.0 EZGO,-500.00,10,-50.00,0.00,0.00,,,-500.00,USD
2026-12-10T08:00:00-0500,Receive Deliver,Reverse Split,SELL_TO_CLOSE,EZGO,Equity,Reverse split: Close 1000.0 EZGO,500.00,1000,0.50,0.00,0.00,,,500.00,USD
2026-12-01T09:35:01-0500,Trade,Buy to Open,BUY_TO_OPEN,EZGO,Equity,Bought 1000 EZGO @ 0.50,-500.00,1000,-0.50,0.00,-0.80,,1001,-500.80,USD
2026-12-01T09:35:01-0500,Money Movement,Balance Adjustment,,,,Regulatory fee adjustment,-0.01,0,,--,0.00,,,-0.01,USD
`, ["2026-12-01T14:35:01Z EZGO buy 1000 0.5 0.8 opens", "2026-12-10 EZGO split 0 0 0", "2026-12-10 EZGO split 0 0 0", "2026-12-18T14:35:01Z EZGO sell 10 40 0.01 closes"], { other: 3 }],

  "Moomoo: an order's second part under it, without a name": [`Side,Symbol,Name,Order Price,Order Qty,Order Amount,Status,Filled@Avg Price,Order Time,Order Type,Fill Qty,Fill Price,Fill Amount,Fill Time,Markets,Currency,Commission,Platform Fees
Sell,CLSK,CleanSpark,13.10,100,1310.00,Filled,100@13.00,"Dec 21, 2026 13:59:00 ET",Limit,100,13.00,1300.00,"Dec 21, 2026 14:00:05 ET",US,USD,0,0.99
Buy,CLSK,CleanSpark,12.10,100,1210.00,Filled,100@12.00,"Dec 21, 2026 09:34:00 ET",Limit,60,12.00,720.00,"Dec 21, 2026 09:35:01 ET",US,USD,0,0.99
,,,,,,,,,,40,12.05,482.00,"Dec 21, 2026 09:35:02 ET",US,USD,,
`, ["2026-12-21T14:35:01Z CLSK buy 60 12 0.99", "2026-12-21T14:35:02Z CLSK buy 40 12.05 0", "2026-12-21T19:00:05Z CLSK sell 100 13 0.99"], {}],

  "Vanguard: the net amount, a fee written as Free": [`Account Number,Trade Date,Settlement Date,Transaction Type,Transaction Description,Investment Name,Symbol,Shares,Share Price,Principal Amount,Commissions and Fees,Net Amount,Accrued Interest,Account Type
12345678,2026-12-22,2026-12-23,Sell,Sell,CLEANSPARK INC,CLSK,-100.00000,13.0000,1300.00,0.03,1299.97,0.0,CASH
12345678,2026-12-21,2026-12-22,Buy,Buy,CLEANSPARK INC,CLSK,100.00000,12.0000,-1200.00,Free,-1200.00,0.0,CASH
`, ["2026-12-21 CLSK buy 100 12 0", "2026-12-22 CLSK sell 100 13 0.03"], {}],
};
for (const [name, [text, fills, left, zone]] of Object.entries(LAYOUTS)) {
  check(name, () => {
    const r = read(text, zone);
    assert.deepStrictEqual([r.fills.map(brief), r.skipped, r.problem], [fills, left, null]);
  });
}
const [ROBINHOOD, SCHWAB, WEBULL, IBKR] = ["Robinhood", "Schwab", "Webull", "Interactive Brokers' statement"].map((x) => LAYOUTS[Object.keys(LAYOUTS).find((k) => k.startsWith(x))][0]);

check("whether a file gives times, and whether it says in which zone", () => {
  const said = (text) => { const r = read(text); return [r.timed, r.zoneSaid]; };
  assert.deepStrictEqual([ROBINHOOD, WEBULL, IBKR].map(said), [[false, true], [true, true], [true, false]]);
  assert.deepStrictEqual(said(plainFile("12/21/2026 09:35:01 EST,CLSK,Buy,1,12", "12/22/2026 09:35:01,CLSK,Sell,1,12")), [true, false]);      // one time without its zone
});
check("an order's parts count when the orders are not listed", () => {
  const parts = lines(IBKR.split("\n").filter((l) => !l.startsWith("Trades,Data,Order")).join("\n"));
  assert.deepStrictEqual(parts, ["2026-12-21T14:35:01Z CLSK buy 40 12 0.4 opens", "2026-12-21T14:35:01Z CLSK buy 60 12 0.6 opens"]);
});

// ---- which way a row went
check("the side stands under any heading that brokers give it, also as one letter", () => {
  for (const head of ["Side", "B/S", "Buy/Sell", "Action", "Order Action", "Trans Code", "Trans Type", "Direction", "Order Side", "Transaction Type", "Transaction", "Activity Type", "Activity", "Trade Type", "Type"]) {
    const sides = (...words) => read(file(`Trade Date,Symbol,${head},Quantity,Price`, ...words.map((w, i) => `12/${21 + i}/2026,CLSK,${w},100,12`))).fills.map((f) => f.side + (f.opens === null ? "" : f.opens ? " opens" : " closes"));
    assert.deepStrictEqual(sides("Bought", "Sold"), ["buy", "sell"], head);
    if (/^(Side|B\/S|Buy\/Sell|Action|Order|Trans |Direction)/.test(head)) assert.deepStrictEqual(sides("B", "S", "SS", "BC"), ["buy", "sell", "sell opens", "buy closes"], head);
    else assert.deepStrictEqual([sides("B", "S"), sides("Bought", "S")], [[], ["buy"]], head);                                                               // under "Type" a letter may mean anything
  }
});
check("under a heading nobody knows, the column that says it most often", () => {
  const rows = ["12/21/2026,CLSK,Sell it soon,100,12,Bought at market", "12/22/2026,CLSK,,100,13,Sold at market"], expected = ["2026-12-21 CLSK buy 100 12 ?", "2026-12-22 CLSK sell 100 13 ?"];
  assert.deepStrictEqual(lines(file("Date,Symbol,Remark,Quantity,Price,What", ...rows)), expected);
  const swapped = rows.map((r) => { const x = r.split(","); return [x[0], x[1], x[5], x[3], x[4], x[2]].join(","); });
  assert.deepStrictEqual(lines(file("Date,Symbol,What,Quantity,Price,Remark", ...swapped)), expected);                                                      // wherever it stands
  assert.deepStrictEqual(lines(file("Date,Symbol,Direction,Quantity,Price,Type", "12/21/2026,CLSK,Long,100,12,Buy", "12/22/2026,CLSK,Long,100,13,Sell")), expected);     // a known one that says something else
});
check("without a column that says it, the sign of the shares, then the sign of the money", () => {
  assert.deepStrictEqual(lines("Date,Symbol,Quantity,Price\n12/21/2026,BOT,100,12\n12/22/2026,BOT,-100,13"), ["2026-12-21 BOT buy 100 12 ?", "2026-12-22 BOT sell 100 13 ?"]);  // a ticker says nothing
  assert.deepStrictEqual(lines("Date,Symbol,Quantity,Price,Amount\n12/21/2026,CLSK,100,12,1200\n12/22/2026,CLSK,-100,13,-1300"), ["2026-12-21 CLSK buy 100 12 0", "2026-12-22 CLSK sell 100 13 0"]);   // the worth of the shares, not the money's way
  const r = read("Date,Symbol,Quantity,Price,Amount\n12/21/2026,CLSK,100,12,-1200\n12/22/2026,CLSK,100,13,1300\n12/23/2026,CLSK,5,13,");
  assert.deepStrictEqual([r.fills.map(brief), r.skipped], [["2026-12-21 CLSK buy 100 12 0", "2026-12-22 CLSK sell 100 13 0"], { "no side": 1 }]);
});
check("a file that never says it is refused, not taken for purchases", () => {
  const r = read("Date,Symbol,Quantity,Price,Amount\n12/21/2026,CLSK,100,12,1200\n12/22/2026,CLSK,100,13,1300");
  assert.deepStrictEqual([r.fills, r.problem, r.skipped], [[], "The file does not say which rows are purchases and which are sales.", { "no side": 2 }]);
});
check("words for a purchase, a sale, a short sale and a cover, and what only sounds like one", () => {
  const side = (t, letters) => { const s = bf.sideOf(t, letters); return s && [s.side, s.opens, s.option, s.undone].join(" "); };
  assert.deepStrictEqual(["Buy", "YOU BOUGHT", "Bot", "Purchase", "Sale", "SLD", "YOU SOLD SHORT QQQ", "sell_short", "Short", "Short Sale", "Short Sell", "Short Sold", "Bought To Cover", "BUY_TO_OPEN", "Sell to Close"].map((t) => side(t)),
    ["buy", "buy", "buy", "buy", "sell", "sell"].map((s) => `${s}  false false`).concat(Array(6).fill("sell true false false"), ["buy false false false", "buy true false false", "sell false false false"]));
  assert.deepStrictEqual(["BTO", "STC", "STO", "BTC"].map((t) => side(t)), ["buy true true false", "sell false true false", "sell true true false", "buy false true false"]);
  assert.deepStrictEqual(["Cancel Buy", "Cancelled Sell Short", "YOU BOUGHT CLSK (CA)"].map((t) => side(t)), ["buy  false true", "sell true false true", "buy  false true"]);
  for (const t of ["DIVIDEND RECEIVED BEST BUY CO", "Reinvest Shares", "Short Term Cap Gain", "Short Seller Fee", "Short Term Cap Gain Reinvest", "", "Buyback", "Seller fee", "Journal", "B", "S"]) assert.strictEqual(side(t), null, t);
  assert.deepStrictEqual(["B", "s", "SS", "bc"].map((t) => side(t, true)), ["buy  false false", "sell  false false", "sell true false false", "buy false false false"]);
});
check("what the file says of opening and closing: in words or by a letter", () => {
  const opens = (head, said) => read(file(`Date,Symbol,Side,Quantity,Price,${head}`, `12/21/2026,CLSK,Sell,1,12,${said}`)).fills[0].opens;
  assert.deepStrictEqual([opens("Pos Effect", "TO OPEN"), opens("Pos Effect", "Closing"), opens("Open/Close", "O"), opens("Open/Close", "C"), opens("Code", "O;P"), opens("Code", "C"), opens("Code", "P"), opens("Pos Effect", "AUTO")],
    [true, false, true, false, true, false, null, null]);
  assert.strictEqual(read("Date,Symbol,Side,Quantity,Price,Pos Effect\n12/21/2026,CLSK,Sell Short,1,12,TO CLOSE").fills[0].opens, true);     // the side's own words come first
});

// ---- what is not a stock's trade
check("options, by any one of the columns that say so; a fund that sells calls is not one", () => {
  const left = (head, said, symbol = "CLSK") => read(file(`Date,Symbol,Side,Quantity,Price,${head}`, `12/21/2026,${symbol},Buy,1,5,${said}`)).skipped;
  for (const [head, said, symbol] of [["Security Type", "OPTN"], ["Asset Class", "Option"], ["Type", "CALL"], ["Description", "CLSK 1/15/2027 Put $5.00"], ["Description", "CALL CLEANSPARK JAN 15 27"], ["Note", "", "CLSK270115C00015000"], ["Note", "", "CLSK 01/15/2027 15.00 C"]]) {
    assert.deepStrictEqual(left(head, said, symbol), { option: 1 }, `${head} ${said} ${symbol}`);
  }
  for (const code of ["BTO", "STC", "STO", "BTC"]) assert.deepStrictEqual(read(`Date,Symbol,Trans Code,Quantity,Price\n12/21/2026,CLSK,${code},1,5`).skipped, { option: 1 }, code);
  for (const [head, said] of [["Security Type", "EQ"], ["Description", "CALLON PETROLEUM CO 12/21/2026"], ["Description", "GLOBAL X NASDAQ 100 COVERED CALL ETF"], ["Description", "CALLAWAY GOLF 5 PUTTERS"], ["Type", "Cash"]]) assert.deepStrictEqual(left(head, said), {}, said);
});
check("currencies, coins, futures, bonds, funds and stocks paid in another currency", () => {
  const left = (head, said, symbol = "CLSK") => read(file(`Date,Symbol,Side,Quantity,Price,${head}`, `12/21/2026,${symbol},Buy,1,5,${said}`)).skipped;
  for (const kind of ["Forex", "Crypto", "Futures", "Bond", "Cash"]) assert.deepStrictEqual(left("Asset Class", kind), { "not a stock": 1 }, kind);
  for (const symbol of ["BTC/USD", "912797AB1", "SWVXX", "TOOLONG"]) assert.deepStrictEqual(left("Note", "", symbol), { "not a stock": 1 }, symbol);
  assert.deepStrictEqual(["CAD", "usd", "$", "US$", ""].map((x) => left("Currency", x)), [{ "not a stock": 1 }, {}, {}, {}, {}]);
});
check("orders that were never filled, and what was filled of one", () => {
  const r = read(plainFile().replace("Price", "Price,Status") + "\n" + ["12/21/2026,CLSK,Buy,1,12,Filled", "12/21/2026,CLSK,Buy,2,12,Executed", "12/21/2026,CLSK,Buy,3,12,Complete", "12/21/2026,CLSK,Buy,4,12,",
    "12/21/2026,CLSK,Buy,5,12,Cancelled", "12/21/2026,CLSK,Buy,6,12,Unfilled", ",CLSK,Buy,7,12,Working", "12/21/2026,CLSK,Buy,8,12,Partially Filled"].join("\n"));
  assert.deepStrictEqual([r.fills.map((f) => f.shares).sort(), r.skipped], [[1, 2, 3, 4], { unfilled: 3, unreadable: 1 }]);     // of the part that was filled this file does not say how much
  for (const head of ["Order Status", "Execution Status", "Fill Status", "State"]) {
    assert.deepStrictEqual(read(`Date,Symbol,Side,Quantity,Price,${head}\n12/21/2026,CLSK,Buy,1,12,Filled\n12/21/2026,CLSK,Buy,5,12,Cancelled`).skipped, { unfilled: 1 }, head);
  }
  const parts = read("Date,Symbol,Side,Quantity,Executed Quantity,Price,Price Executed,Status\n12/21/2026,CLSK,Buy,100,40,12.50,12.00,Partially Filled\n12/21/2026,CLSK,Buy,100,0,12.50,,Partially Filled");
  assert.deepStrictEqual([parts.fills.map(brief), parts.skipped], [["2026-12-21 CLSK buy 40 12 ?"], { unfilled: 1 }]);
});
check("the parts under an order: only rows without a name and a side but with a day, and as little filled as their order", () => {
  const under = (...rows) => { const r = read(file("Symbol,Side,Status,Quantity,Price,Date", "CLSK,Buy,Filled,60,12,12/21/2026 09:35:00", ...rows)); return [r.fills.map((f) => [f.symbol, f.side, f.shares].join(" ")), r.skipped]; };
  assert.deepStrictEqual(under(",,,40,12,12/21/2026 09:35:01"), [["CLSK buy 60", "CLSK buy 40"], {}]);
  assert.deepStrictEqual(under(",,,100,12,"), [["CLSK buy 60"], {}]);            // a total
  assert.deepStrictEqual(under(",Sell,,40,12,12/21/2026 09:35:01"), [["CLSK buy 60"], { "not a stock": 1 }]);
  assert.deepStrictEqual(under("MARA,Buy,Cancelled,100,20,12/21/2026 09:36:00", ",,,40,20,12/21/2026 09:36:01"), [["CLSK buy 60"], { unfilled: 2 }]);
});
check("a trade is not taken for headings, whatever words stand in its row", () => {
  const rows = ["12/21/2026,TQQQ,ETF,Buy,10,80,Filled", "12/22/2026,TQQQ,ETF,Sell,10,82,Filled", "12/22/2026,CLSK,Stock,Buy,100,12,Filled", "12/23/2026,CLSK,Stock,Sell,100,10,Filled", "12/28/2026,TQQQ,ETF,Buy,10,81,Filled", "12/29/2026,TQQQ,ETF,Sell,10,75,Filled"];
  const r = read(file("Trade Date,Symbol,Security Type,Side,Quantity,Price,Status", ...rows));
  assert.deepStrictEqual([r.fills.map((f) => [f.symbol, f.side, f.price].join(" ")), r.skipped], [["TQQQ buy 80", "TQQQ sell 82", "CLSK buy 12", "CLSK sell 10", "TQQQ buy 81", "TQQQ sell 75"], {}]);
  const spoiled = ["21.12.2026,CLSK,Stock,Buy,100,12,Filled", "12/22/2026,CLSK,Stock,Buy,,,Filled", rows[2]];                                                 // a day that cannot be read, a row without numbers
  const left = read(file("Trade Date,Symbol,Security Type,Side,Quantity,Price,Status", ...spoiled));
  assert.deepStrictEqual([left.fills.length, left.skipped], [1, { unreadable: 2 }]);
  const more = ["", "Holdings", "Symbol,Name,Quantity,Price,Bought,Sold", "12/21/2026,CLSK,Buy,1,12"];                                                          // another part's own headings do end it
  assert.deepStrictEqual([lines(file("Date,Symbol,Side,Quantity,Price,Note", "12/21/2026,CLSK,Buy,100,12,", ...more)).length, lines(file("Date,Symbol,Side,Quantity,Price,Note", "12/21/2026,CLSK,Buy,100,12,", ...more.slice(3))).length], [1, 2]);
});
check("a trade taken back is not one: with its row the earlier like one goes, never a later one", () => {
  const rows = (...r) => file('"Date","Action","Symbol","Quantity","Price"', ...r);
  const a = read(rows("12/22/2026,Cancel Buy,CLSK,100,12", "12/21/2026,Buy,CLSK,50,12", "12/21/2026,Buy,MARA,100,12", "12/21/2026,Sell,CLSK,100,12", "12/21/2026,Buy,CLSK,100,12.5", "12/21/2026,Buy,CLSK,100,12"));
  assert.deepStrictEqual([a.fills.map((f) => [f.symbol, f.side, f.shares, f.price].join(" ")).sort(), a.skipped], [["CLSK buy 100 12.5", "CLSK buy 50 12", "CLSK sell 100 12", "MARA buy 100 12"], { other: 1 }]);
  assert.deepStrictEqual(lines(rows("12/21/2026,Cancel Buy,CLSK,100,12", "12/22/2026,Buy,CLSK,100,12")), ["2026-12-22 CLSK buy 100 12 ?"]);
  const two = read("Date,Account Number,Action,Symbol,Quantity,Price\n12/21/2026,X1111,Buy,CLSK,100,12\n12/21/2026,X2222,Buy,CLSK,100,12\n12/22/2026,X2222,Cancel Buy,CLSK,100,12").fills;
  assert.deepStrictEqual([two.length, two[0].account], [1, read("Date,Account Number,Action,Symbol,Quantity,Price\n12/21/2026,X1111,Buy,CLSK,100,12").fills[0].account]);       // of the same account
});

// ---- splits
check("a split is noted on its day, by whatever the broker writes", () => {
  const day = (row) => read(file("Date,Symbol,Action,Quantity,Price,Amount", "12/01/2026,NVDA,Buy,10,1200,-12000", row)).fills.map(brief);
  for (const row of ["12/10/2026,NVDA,SPL,90,,", "12/10/2026,NVDA,SPR,10S,,", "12/10/2026,NVDA,Stock Split,90,,", "12/10/2026,NVDA,Reverse Split,-9,,", "12/10/2026,NVDA,DISTRIBUTION,90,,", "12/10/2026,NVDA,Journal,90,0,0"]) {
    assert.deepStrictEqual(day(row), ["2026-12-01 NVDA buy 10 1200 0", "2026-12-10 NVDA split 0 0 0"], row);
  }
  for (const row of ["12/10/2026,NVDA,Dividend,90,1,90", "12/10/2026,NVDA,Journal,90,,5", "12/10/2026,NVDA,Journal,90,3,", "12/10/2026,NVDA,Dividend,,,4.10", "12/10/2026,NVDA,Shares on Loan,-10,,", "12/10/2026,,Stock Split,90,,", "soon,NVDA,Stock Split,90,,"]) {
    assert.deepStrictEqual(day(row), ["2026-12-01 NVDA buy 10 1200 0"], row);
  }
  assert.deepStrictEqual(read(file("Date,Symbol,Action,Quantity,Price", "12/01/2026,NVDA,Buy,10,1200", "12/10/2026,NVDA,Journal,-10,", "12/10/2026,NVDA,Journal,10,")).fills.map((f) => f.side), ["buy"]);     // out and in again
  assert.deepStrictEqual(lines(file("Date,Symbol,Side,Quantity,Price,Description", "12/01/2026,SPLT,Buy,10,12,SPLIT ROCK INC")), ["2026-12-01 SPLT buy 10 12 ?"]);      // a company's name
});
check("a split counts from the day it is booked, a trade from the day it was made", () => {
  const schwab = (...rows) => lines(file('"Date","Action","Symbol","Description","Quantity","Price","Fees & Comm","Amount"', ...rows));
  const posted = '"12/14/2026 as of 12/11/2026"', sold = `${posted},"Sell","NVDA","NVIDIA","4","$1,210.00","","$4,840.00"`, bought = '"12/01/2026","Buy","NVDA","NVIDIA","10","$1,200.00","","-$12,000.00"';
  for (const row of [`${posted},"Stock Split","NVDA","NVIDIA","54","","",""`, `${posted},"Journal","NVDA","NVIDIA","54","","",""`]) {
    assert.deepStrictEqual(schwab(row, sold, bought), ["2026-12-01 NVDA buy 10 1200 0", "2026-12-11 NVDA sell 4 1210 0", "2026-12-14 NVDA split 0 0 0"], row);                    // sold on the 11th, at the old price
  }
});
check("a split in another section, as Interactive Brokers lists it, with the later of its two days", () => {
  const trades = IBKR.slice(0, IBKR.indexOf("Transfers,Header")), head = "Corporate Actions,Header,Asset Category,Currency,Report Date,Date/Time,Description,Quantity,Proceeds,Value,Realized P/L,Code";
  const alone = read(`${trades}${head}\nCorporate Actions,Data,Stocks,USD,,"2026-12-21, 20:25:00","CLSK(US18452B2097) Split 10 for 1 (CLSK, CLEANSPARK INC, US18452B2097)",90,0,0,0,`);
  assert.deepStrictEqual(alone.fills.filter((f) => f.side === "split").map(brief), ["2026-12-21 CLSK split 0 0 0"]);     // the day in New York
  const r = read(`${trades}${head}
Corporate Actions,Data,Stocks,USD,2026-12-22,"2026-12-21, 20:25:00","CLSK(US18452B2097) Split 10 for 1 (CLSK, CLEANSPARK INC, US18452B2097)",90,0,0,0,
Corporate Actions,Data,Stocks,USD,2026-12-22,"2026-12-21, 20:25:00","BBY(US0865161014) Cash Dividend USD 0.94 per Share",0,9.4,0,0,
`);
  assert.deepStrictEqual([r.fills.filter((f) => f.side === "split").map(brief), r.fills.length, r.skipped], [["2026-12-22 CLSK split 0 0 0"], 4, { "not a stock": 2, option: 1, other: 1 }]);
});

// ---- which of a day's rows came first
const trade = (d, side, price) => `12/${d}/2026,CLSK,${side},100,${price}`;
const DAYS = [[21, 10, 11], [22, 20, 19], [23, 5, 6]];                          // bought at, sold at
const DAY_TRADES = DAYS.flatMap(([d, bought, sold]) => [trade(d, "Buy", bought), trade(d, "Sell", sold)]);
const byDay = (order) => order.map((d) => d.join(" "));
check("the same trades listed in four ways are read the same, and the other order is offered where the file leaves it open", () => {
  const down = DAY_TRADES, up = down.slice().reverse();
  const newestDayFirst = DAYS.slice().reverse().flatMap(([d, bought, sold]) => [trade(d, "Buy", bought), trade(d, "Sell", sold)]);
  const salesFirst = DAYS.flatMap(([d, bought, sold]) => [trade(d, "Sell", sold), trade(d, "Buy", bought)]);
  const expected = lines(plainFile(...down));
  assert.deepStrictEqual(expected.map((x) => x.split(" ").slice(2, 5).join(" ")), byDay([["buy", 100, 10], ["sell", 100, 11], ["buy", 100, 20], ["sell", 100, 19], ["buy", 100, 5], ["sell", 100, 6]]));
  const results = [down, up, newestDayFirst, salesFirst].map((rows) => read(plainFile(...rows)));
  assert.deepStrictEqual(results.map((r) => r.fills.map(brief)), Array(4).fill(expected));
  assert.deepStrictEqual(results.map((r) => r.other !== null), [false, false, true, true]);
  assert.deepStrictEqual(results[2].other.map((f) => f.side), ["sell", "buy", "sell", "buy", "sell", "buy"]);          // each day turned, the days as they were
});
check("a file of one day: the way that closes nothing unopened, and the other is offered", () => {
  for (const rows of [["12/21/2026,CLSK,Buy,100,12", "12/21/2026,CLSK,Sell,100,13"], ["12/21/2026,CLSK,Sell,100,13", "12/21/2026,CLSK,Buy,100,12"]]) {
    const r = read(plainFile(...rows));
    assert.deepStrictEqual([r.fills.map((f) => f.side), r.other.map((f) => f.side)], [["buy", "sell"], ["sell", "buy"]]);
  }
  const short = ["12/22/2026,MARA,Buy to Cover,50,18", "12/22/2026,MARA,Sell Short,50,20"];
  for (const listed of [short, short.slice().reverse()]) assert.deepStrictEqual(read(plainFile(...listed)).fills.map((f) => f.side), ["sell", "buy"]);
});
check("what is held is counted by account, and starts anew at a split", () => {
  const sides = (text, day) => read(text).fills.filter((f) => f.at === day && f.side !== "split").map((f) => f.side);
  const split = ["12/01/2026,NVDA,Buy,10,1200", "12/10/2026,NVDA,Stock Split,90,", "12/11/2026,NVDA,Sell,10,121", "12/11/2026,NVDA,Buy,10,120"];
  assert.deepStrictEqual(sides(plainFile(...split), "2026-12-11"), ["buy", "sell"]);                                                                          // not the ten from before it
  const accounts = ["12/01/2026,X1111,NVDA,Buy,10,120", "12/11/2026,X2222,NVDA,Sell,10,121", "12/11/2026,X2222,NVDA,Buy,10,120"];
  assert.deepStrictEqual(sides(file("Date,Account Number,Symbol,Side,Quantity,Price", ...accounts), "2026-12-11"), ["buy", "sell"]);                             // not the other account's
  assert.deepStrictEqual(sides(file("Date,Account Number,Symbol,Side,Quantity,Price", ...accounts.map((r) => r.replace("X2222", "X1111"))), "2026-12-11"), ["sell", "buy"]);
});
check("where neither way closes more, the way the days run", () => {
  const rows = ["12/21/2026,CLSK,Buy,1,12", "12/21/2026,CLSK,Buy,2,12", "12/22/2026,CLSK,Buy,3,12", "12/22/2026,CLSK,Buy,4,12"];
  const [down, up] = [rows, rows.slice().reverse()].map((r) => read(plainFile(...r)));
  assert.deepStrictEqual([down.fills.map((f) => f.shares), up.fills.map((f) => f.shares), down.other.map((f) => f.shares)], [[1, 2, 3, 4], [1, 2, 3, 4], [2, 1, 4, 3]]);
});
check("a file of one day does not say which way it runs: the newest first, as the brokers list that give only days, and the other way is given too", () => {
  const { fills, other, against } = read(plainFile("12/21/2026,CLSK,Buy,100,11", "12/21/2026,CLSK,Sell,100,13", "12/21/2026,CLSK,Buy,100,12"));
  assert.deepStrictEqual([fills.map((f) => f.price), other.map((f) => f.price), against], [[12, 13, 11], [11, 13, 12], false]);
  assert.deepStrictEqual(read(plainFile("12/21/2026,CLSK,Buy,100,12", "12/21/2026,CLSK,Sell,100,13")).fills.map((f) => f.side), ["buy", "sell"]);      // unless a sale would then come before its purchase
  assert.deepStrictEqual(read(plainFile("12/21/2026,CLSK,Buy,1,12", "12/21/2026,CLSK,Buy,2,12", "12/22/2026,CLSK,Buy,3,12")).fills.map((f) => f.shares), [1, 2, 3]);      // two days say it
});
check("times decide, whatever the order of the rows, and a split comes before them; a row that has none keeps its place among that day's", () => {
  const rows = ["12/21/2026 10:00:00,CLSK,Buy,1,12", "12/20/2026 23:30:00,CLSK,Buy,3,12", "12/21/2026,CLSK,Stock Split,9,", "12/21/2026 09:00:00,CLSK,Buy,4,12"];
  for (const order of [rows, rows.slice().reverse()]) assert.deepStrictEqual(read(plainFile(...order)).fills.map((f) => f.shares), [3, 0, 4, 1]);
  const f = (at, shares, more) => ({ at, symbol: "CLSK", side: "buy", opens: null, shares, price: 12, fees: null, account: "a", ...more });
  const T = (time) => `2026-12-21T${time}:00.000Z`, sorted = (...some) => bf.inOrder(some).map((x) => x.shares);
  assert.deepStrictEqual(sorted(f("2026-12-21", 1), f(T("15:00"), 2), f("2026-12-21", 3), f(T("14:35"), 4), f(T("20:00"), 5), f("2026-12-21", 6)), [1, 4, 3, 2, 5, 6]);          // the 2, 4 and 5 stand by their times, in the places they had together
  assert.deepStrictEqual(sorted(f(T("15:00"), 1), f("2026-12-20", 2), f("2026-12-22", 3), f(T("14:35"), 4)), [2, 4, 1, 3]);                                                      // another day's
  assert.deepStrictEqual(sorted(f("2026-12-22T15:00:00.000Z", 1), f(T("14:35"), 2), f("2026-12-21", 3), f(T("20:00"), 4)), [2, 3, 4, 1]);                                        // the newest day first: each day has its own places
  for (const more of [{ symbol: "MARA" }, { account: "b" }]) assert.deepStrictEqual(sorted(f(T("15:00"), 1), f("2026-12-21", 2, more), f(T("14:35"), 3)), [2, 3, 1], more);     // another stock's, another account's
  assert.deepStrictEqual(sorted(f(T("15:00"), 1), f("2026-12-21", 0, { side: "split" }), f(T("14:35"), 2)), [0, 2, 1]);                                                         // a split has no time and says nothing of theirs
  assert.deepStrictEqual(sorted(f("2026-12-22T01:30:00.000Z", 1), f("2026-12-21", 2), f(T("14:35"), 3)), [3, 2, 1]);                                                            // half past eight in the evening in New York
  const once = bf.inOrder([f(T("15:00"), 1), f("2026-12-21", 2), f(T("14:35"), 3)]);
  assert.deepStrictEqual([bf.inOrder(once), bf.inOrder([])], [once, []]);
});

// ---- numbers, days, times
check("rows that cannot be trusted are left out, and why", () => {
  const r = read(["Date,Symbol,Side,Quantity,Price,Amount", "12/21/2026,CLSK,Buy,100,12,-1200", "13/21/2026,CLSK,Buy,1,12,-12", "02/30/2026,CLSK,Buy,1,12,-12", "12/21/2026,CLSK,Buy,1,twelve,-12", ",CLSK,Buy,1,12,-12",
    '12/21/2026,CLSK,Buy,"1,23",12,-1476', "12/21/2026,CLSK,Buy,,12,-1200", "12/21/2026,CLSK,Buy,0,12,0", "12/21/2026,CLSK,Buy,10,0,0", "12/21/2026,CLSK,Buy,1,000,12.00,-12000.00", "12/21/2026,CLSK,Buy,1.23,100,-1200"].join("\n"));
  assert.deepStrictEqual([r.fills.map(brief), r.skipped], [["2026-12-21 CLSK buy 100 12 0"], { unreadable: 9, sum: 1 }]);
});
check("a row with more cells than headings has shifted, though its numbers look right", () => {
  const r = read(plainFile("12/21/2026,CLSK,Buy,1,200,12.00", "12/22/2026,CLSK,Buy,1200,12.00,"));             // 1,200 shares at $12, not 1 at $200
  assert.deepStrictEqual([r.fills.map(brief), r.skipped], [["2026-12-22 CLSK buy 1200 12 ?"], { unreadable: 1 }]);
});
check("a row whose total is off by more than 2%, its fees and a dollar is left out", () => {
  const row = (total, fee) => read(file("Date,Symbol,Side,Quantity,Price,Commission,Amount", `12/21/2026,CLSK,Buy,100,12,${fee},${total}`)).skipped;
  assert.deepStrictEqual([row(-1225, 0), row(-1225.01, 0), row(-1235, 10), row(-1235.01, 10), row(-1175, 0), row(-1174.99, 0)], [{}, { sum: 1 }, {}, { sum: 1 }, {}, { sum: 1 }]);
});
check("fees: all their columns, or what the total holds beyond shares times price; unknown when the file has neither", () => {
  const fee = (head, row) => read(file(`Date,Symbol,Side,Quantity,Price${head}`, `12/21/2026,CLSK,${row}`)).fills[0].fees;
  assert.deepStrictEqual([fee(",Commission,Reg Fee,Amount", "Buy,100,12,1,0.5,-1200"), fee(",Commission,Amount", "Buy,100,12,1,-1203"), fee(",Amount", "Buy,100,12,-1202.5"), fee(",Amount", "Sell,100,12,1199.25"), fee(",Commission", "Buy,100,12,-1"),
    fee("", "Buy,100,12"), fee(",Amount", "Buy,100,12,"), fee(",Comm in USD", "Buy,100,12,-0.35")], [1.5, 3, 2.5, 0.75, 1, null, null, 0.35]);
});
check("a comma that is a decimal one is refused, not read as a hundred times as much", () => {
  for (const rows of [["2026-12-21;CLSK;Buy;100;12,50", "2026-12-22;CLSK;Sell;100;13,00"], ["2026-12-21;CLSK;Buy;1,500;12"]]) {
    const r = read(["Date;Symbol;Side;Quantity;Price", ...rows].join("\n"));
    assert.deepStrictEqual([r.fills, r.problem, r.skipped], [[], EMPTY, { unreadable: rows.length }]);
  }
  assert.deepStrictEqual(lines("Date;Symbol;Side;Quantity;Price\n2026-12-21;CLSK;Buy;1500;12.50"), ["2026-12-21 CLSK buy 1500 12.5 ?"]);
  assert.deepStrictEqual(["$1,234.50", "($12.00)", "@4.41", "+100", "-100", "\u2212100", ".5", "-$3", "5 USD", "1,234,567", "12,50", "1,23", "12,5000", "", "n/a", "1.2.3", undefined].map((x) => bf.amount(x)),
    [1234.5, -12, 4.41, 100, -100, -100, 0.5, -3, 5, 1234567, null, null, null, null, null, null, null]);
});
check("days and times", () => {
  const at = (t, z = NY) => bf.when(t, z)?.at ?? null;
  assert.deepStrictEqual(["12/24/2026", "12/24/26", "12-24-2026", "2026-12-24", "20261224", "Dec 24, 2026", "Dec-24-2026", "December 24, 2026", "12/24/2026 00:00:00", "12/28/2026 as of 12/24/2026"].map((t) => at(t)), Array(10).fill("2026-12-24"));
  assert.deepStrictEqual(["2026-12-24T15:31:05Z", "2026-12-24T15:31:05.123Z", "2026-12-24 10:31:05-05:00", "2026-12-24T15:31:05+0000", "12/24/2026 10:31:05 AM", "12/24/26 10:31:05", "20261224;103105", "2026-12-24, 10:31:05", "Dec 24, 2026 10:31:05 ET",
    "12/24/2026 09:31:05 CST", "12/24/2026 08:31:05 MST", "12/24/2026 07:31:05 PST"].map((t) => at(t)), Array(12).fill("2026-12-24T15:31:05.000Z"));
  assert.deepStrictEqual([at("07/01/2026 10:00"), at("07/01/2026 10:00 EDT"), at("07/01/2026 07:00 PDT"), at("07/01/2026 10:00", "UTC"), at("07/01/2026 08:00", "America/Denver"), at("12/24/2026 12:05 AM"), at("12/24/2026 12:05 PM")],
    ["2026-07-01T14:00:00.000Z", "2026-07-01T14:00:00.000Z", "2026-07-01T14:00:00.000Z", "2026-07-01T10:00:00.000Z", "2026-07-01T14:00:00.000Z", "2026-12-24T05:05:00.000Z", "2026-12-24T17:05:00.000Z"]);
  assert.deepStrictEqual(["2026-12-24T05:00:00Z", "12/23/2026 23:00:00 CST", "12/24/2026 00:00 PST", "12/24/2026 12:00 AM"].map((t) => at(t)), Array(4).fill("2026-12-24"));    // midnight, as written or in New York: a day, not a trade in the night
  assert.strictEqual(at("12/24/2026 00:00:00", "America/Chicago"), "2026-12-24");
  assert.deepStrictEqual(["", "soon", "24/12/2026", "12/24/2026 25:00", "12/24/2026 10:61", "12/24/2026 13:00 PM", "12/24/2026 10:00 XYZ", "12/24/1888", "Foo 24, 2026", "12/24/20266", "20261224103"].map((t) => at(t)), Array(11).fill(null));
  assert.deepStrictEqual([bf.newYorkDay("2026-12-24T03:00:00.000Z"), bf.newYorkDay("2026-12-24T05:00:00.000Z"), bf.newYorkDay("2026-12-24")], ["2026-12-23", "2026-12-24", "2026-12-24"]);
});
check("a day and a time in two columns", () => {
  assert.deepStrictEqual(lines("Trade Date,Time,Symbol,Side,Quantity,Price\n12/21/2026,09:35:01,CLSK,Buy,1,12\n12/22/2026,,CLSK,Buy,2,12"), ["2026-12-21T14:35:01Z CLSK buy 1 12 ?", "2026-12-22 CLSK buy 2 12 ?"]);
  assert.deepStrictEqual(lines("Execution Time,Symbol,Side,Quantity,Price\n12/21/2026,CLSK,Buy,1,12"), ["2026-12-21 CLSK buy 1 12 ?"]);     // one column, whatever it is called
});
check("a file that writes the day first is told by a day past 12, unless a month past 12 says otherwise", () => {
  assert.deepStrictEqual(lines(plainFile("05/12/2026,CLSK,Buy,1,12", "21/12/2026,CLSK,Sell,1,13")), ["2026-12-05 CLSK buy 1 12 ?", "2026-12-21 CLSK sell 1 13 ?"]);
  const both = read(plainFile("05/12/2026,CLSK,Buy,1,12", "21/12/2026,CLSK,Buy,1,13", "12/22/2026,CLSK,Sell,1,13"));
  assert.deepStrictEqual([both.fills.map(brief), both.skipped], [["2026-05-12 CLSK buy 1 12 ?", "2026-12-22 CLSK sell 1 13 ?"], { unreadable: 1 }]);
  assert.deepStrictEqual(lines(plainFile("05/12/2026,CLSK,Buy,1,12")), ["2026-05-12 CLSK buy 1 12 ?"]);        // nothing tells: as US brokers write it
});
check("tickers", () => {
  assert.deepStrictEqual(["clsk", "BRK/B", "BRK B", "BRK-B", "BRK.B", "AACT.WS", "SWVXX", "GOOGX", "SPXL", "TOOLONG", "BTC/USD", "", "-CLSK270115C15", "123"].map(bf.ticker),
    ["CLSK", "BRK.B", "BRK.B", "BRK.B", "BRK.B", "AACT.WS", null, null, "SPXL", null, null, null, null, null]);
});

// ---- cells and headings
check("cells: what separates them, quotes, doubled quotes, line ends, and a quote that is never closed", () => {
  assert.deepStrictEqual(["a,b;c,d", "a\tb\tc,d", "a;b;c", "abc"].map(bf.separator), [",", "\t", ";", ","]);
  assert.strictEqual(bf.separator("Report, made today\na;b;c\n1;2;3\n"), ";");                            // by several lines, not the first
  assert.deepStrictEqual(bf.cells('a;b;c\n1;"2;""x""\n3";4'), [["a", "b", "c"], ["1", '2;"x"\n3', "4"]]);
  assert.deepStrictEqual(bf.cells("a,b\r\n1,2\r3,4\n"), [["a", "b"], ["1", "2"], ["3", "4"]]);
  assert.deepStrictEqual(bf.cells('a,"b\n1,2\n'), [["a", '"b'], ["1", "2"]]);
  assert.deepStrictEqual(bf.cells("a,5' 6\",b"), [["a", "5' 6\"", "b"]]);                                // not at the start of a cell: a character
  const r = read('Date,Symbol,Side,Quantity,Price,Note\n12/21/2026,CLSK,Buy,100,12,"6 inch\n12/22/2026,CLSK,Sell,100,13,\n12/23/2026,MARA,Buy,10,20,\n');
  assert.deepStrictEqual([r.fills.length, r.skipped], [3, {}]);
});
check("a byte order mark right before the headings", () => {
  for (const text of ["\uFEFFDate,Symbol,Side,Qty,Price\n12/21/2026,CLSK,Buy,100,12", '\uFEFF"Date","Symbol","Side","Qty","Price"\n"12/21/2026","CLSK","Buy","100","12"']) assert.deepStrictEqual(lines(text), ["2026-12-21 CLSK buy 100 12 ?"]);
});
check("of two columns that fit, what was filled comes before what was ordered", () => {
  const head = "Status,Placed Time,Filled Time,Symbol,Side,Total Qty,Filled Qty,Limit Price (USD),Price (USD),Avg Fill Price (USD)";
  assert.deepStrictEqual(lines(`${head}\nFilled,12/21/2026 09:30:00,12/21/2026 09:35:01,CLSK,Buy,100,40,12.60,12.50,12.00`), ["2026-12-21T14:35:01Z CLSK buy 40 12 ?"]);
});
check("nothing to read says why", () => {
  for (const text of ["", "\n\n", "   \n", ",,\n"]) assert.strictEqual(read(text).problem, "The file is empty.");
  for (const text of ["hello", "a,b,c\n1,2,3", "Date,Symbol,Side,Price\n12/21/2026,CLSK,Buy,12", "Date,Symbol,Side,Quantity\n12/21/2026,CLSK,Buy,1", "Date,Side,Quantity,Price\n12/21/2026,Buy,1,12", "Symbol,Side,Quantity,Price\nCLSK,Buy,1,12",
    "{\"a\": 1}", "%PDF-1.7\n1 0 obj", "PK\u0003\u0004\uFFFD\uFFFD"]) assert.ok(read(text).problem.startsWith("No row of headings with a date, a symbol, a quantity and a price was found."), text);
  for (const text of [plainFile(), plainFile("12/21/2026,CLSK,Stock Split,9,"), plainFile("12/21/2026,BTC/USD,Buy,1,1")]) assert.deepStrictEqual([read(text).problem, read(text).fills, read(text).other], [EMPTY, [], null]);
});
check("the account of a file: by its number, in whatever file it stands, else by its name and what the file looks like; never the number itself", () => {
  const codes = (head, ...some) => read(file(`Date,${head},Symbol,Side,Quantity,Price`, ...some.map((x, i) => `12/${21 + i}/2026,${x},CLSK,Buy,100,12`))).fills.map((f) => f.account);
  const [a, b, c] = codes("Account Number", "X12345678", "212345678", "x1234-5678");
  assert.ok(a === c && a !== b && [a, b].every((x) => /^#\w+$/.test(x) && !/\d{4}/.test(x)), [a, b, c].join(" "));
  assert.deepStrictEqual([codes("Account", "X12345678")[0], codes("Note,Account ID", ",X12345678")[0]], [a, a]);                                                 // another file that names it
  const [mine, retirement, again] = codes("Account Name", "Individual", "Roth IRA 2", "INDIVIDUAL");
  assert.ok(mine === again && mine !== retirement && ![mine, retirement].some((x) => x === "" || x.startsWith("#")));
  assert.notStrictEqual(codes("Note,Account Name", ",Individual")[0], mine);     // the same name in a file of another broker
  assert.deepStrictEqual(codes("Account", "My 401k", "Individual ...4321").map((x) => x[0] === "#"), [false, true]);                                           // the last four figures are a number, a plan's name is none
  const [plain1, plain2, other] = [plainFile("12/21/2026,CLSK,Buy,1,12"), plainFile("12/22/2026,MARA,Sell,1,12"), "Trade Date,Symbol,Side,Quantity,Price\n12/21/2026,CLSK,Buy,1,12"].map((t) => read(t).fills[0].account);
  assert.ok(plain1 === plain2 && plain1 !== other && ![plain1, other].some((x) => x === "" || x.startsWith("#")));
  assert.strictEqual(read(plainFile("12/21/2026,CLSK,Buy,1,12", "", "Symbol,Name,Quantity,Price", "CLSK,CleanSpark,1,13")).fills[0].account, plain1);            // whatever follows the trades
  assert.deepStrictEqual(read(plainFile("12/21/2026,CLSK,Buy,1,12", "12/22/2026,CLSK,Stock Split,9,")).fills.map((f) => f.account), [plain1, ""]);               // a split is of every account
});
console.log(`${n} checks passed`);
