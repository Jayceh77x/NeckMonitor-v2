"""Publish anonymized one-second BLE replay evidence to the guarded ECS template."""

import argparse
import base64
import hashlib
import json
import os
import re
import shlex
import subprocess
import sys
from collections import defaultdict
from pathlib import Path
from statistics import median

CLOUD = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(CLOUD / "姿态离线评估"))
from ble_archive import analyze_archive

REMOTE = r"""
import hashlib, html, os, shutil, tempfile
from datetime import datetime, timezone
from pathlib import Path
from urllib.error import HTTPError
from urllib.parse import quote
from urllib.request import ProxyHandler, urlopen

now = datetime.now(timezone.utc)
root = Path(P["remote_root"])
target = root/"app/api/session_review.html"
old = target.read_bytes()
assert hashlib.sha256(old).hexdigest() == P["expected"]
assert b'id="ble-derived-archive"' not in old
assert old.count(b"</main>") == 1
series, summary = P["series"], P["summary"]
assert set(summary) == {"longest_conditional_s", "observation_line_met", "wear_state_known"}
assert 2 <= len(series) <= 300 and all(len(row)==3 and row[0]==i for i,row in enumerate(series))
digest = hashlib.sha256(json.dumps([series,summary],separators=(",",":")).encode()).hexdigest()
env = dict(line.split("=",1) for line in (root/".env").read_text().splitlines() if "=" in line and not line.lstrip().startswith("#"))
assert not env.get("DEEPSEEK_API_KEY")
auth={"Authorization":"Basic "+base64.b64encode(("review:"+env["SESSION_REVIEW_PASSWORD"]).encode()).decode()}

def get(path,headers=None):
    try:
        with urlopen(Request("http://127.0.0.1:8080"+path,headers=headers or {}),timeout=4) as response:
            return response.status,response.headers,response.read()
    except HTTPError as exc:
        return exc.code,exc.headers,b""

before_paths = sorted(json.loads(get("/openapi.json")[2])["paths"])
assert get("/docs")[0]==200 and get("/review/session")[0]==401
status, headers, _ = get("/review/session",{"Host":P["public_host"]})
assert status == 404 and "WWW-Authenticate" not in headers
device=json.loads(get("/api/v1/device/"+quote(P["device_id"],safe="")+"/status")[2])["data"]
assert not device["online"] and "bench" in device["fw_ver"] and device["latest_ts"] < P["capture_started_at"]

actions={"check_wear":"先确认装置仍在佩戴，再解释大角度偏转。","check_reference":"重新佩戴后，先记录稳定平视作参考。"}
http_status=None
direct=build_opener(ProxyHandler({}),NoRedirect())
def open_official(request,timeout):
    global http_status
    try:
        response=direct.open(request,timeout=timeout)
    except HTTPError as exc:
        http_status=exc.code
        raise
    http_status=response.status
    return response

advice=choose_advice(summary,actions,key=P.pop("key"),open_response=open_official)
official=advice["status"]=="deepseek" and http_status==200

def track(index,title,unit):
    vals=[row[index] for row in series if row[index] is not None]
    if not vals:
        return f"<p>{title} 无可用样本。</p>"
    lo,hi=min(vals),max(vals)
    if hi==lo: hi+=1
    dots=[]
    for row in series:
        val=row[index]
        if val is None: continue
        left=row[0]/(len(series)-1)*100
        top=100*(hi-val)/(hi-lo)
        dots.append(f'<i style="left:{left:.3f}%;top:{top:.3f}%" title="{row[0]} 秒 · {val:.1f} {unit}"></i>')
    return (f'<figure><figcaption>{title} <span>{lo:.1f} ～ {hi:.1f} {unit}</span></figcaption>'
            +'<div class="dots">'+''.join(dots)+f'</div><div class="axis"><span>0 秒</span><span>{len(series)-1} 秒</span></div></figure>')

rows = "".join("<tr>"+"".join("<td>"+("—" if value is None else str(value))+"</td>" for value in row)+"</tr>" for row in series)
message = ("DeepSeek 官方 deepseek-flash，HTTP 200。"+advice["text"] if official
           else "DeepSeek 本次暂不可用，保留以下规则与归档结果。")
section = (
    '<section class="evidence" id="ble-derived-archive"><h2>真人 BLE 归档 · 按秒派生回放</h2>'
    +'<p>手动上传的真人归档。此图使用相对采集时间，表示已保存证据。没有同期实时 IoTDA 记录。动作提示不能标定实际动作或佩戴。</p>'
    +f'<p>ECS 接收（UTC）<time>{now.isoformat(timespec="seconds")}</time>。归档指纹 {digest[:16]}。</p>'
    +f'<p>原规则最长条件偏转 {summary["longest_conditional_s"]:.2f} 秒，30 秒观察线{"已达到" if summary["observation_line_met"] else "未到达"}。佩戴未知。试验候选的佩戴待确认状态需要独立验证。</p>'
    +track(1,"每秒横滚变化中位数","°")+track(2,"每秒原规则连续计时峰值","秒")
    +f'<p>{html.escape(message)}</p><p>建议仅关联本归档汇总。页面查询与刷新只读取已生成证据。</p>'
    +'<details><summary>核对逐秒派生值</summary><div class="table"><table><thead><tr>'
    +'<th>相对秒</th><th>横滚变化 °</th><th>计时峰值 秒</th></tr></thead><tbody>'+rows+'</tbody></table></div></details></section>'
)
content = old.replace(b"</main>",section.encode()+b"</main>")
assert target.read_bytes() == old
backup=root/(".review-ble-backup-"+now.strftime("%Y%m%d-%H%M%S"))
backup.mkdir(mode=0o700)
shutil.copy2(target,backup/target.name)
temp=None
try:
    with tempfile.NamedTemporaryFile(dir=target.parent,delete=False) as handle:
        temp=Path(handle.name)
        handle.write(content)
    temp.chmod(target.stat().st_mode & 0o777)
    os.replace(temp,target)
    s,_,body=get("/review/session",auth)
    assert s==200 and b'id="ble-derived-archive"' in body and b'id="deepseek-evidence"' in body
    assert digest[:16].encode() in body and str(summary["longest_conditional_s"]).encode() in body
    status,headers,_=get("/review/session",{"Host":P["public_host"]})
    assert status==404 and "WWW-Authenticate" not in headers and get("/review/session")[0]==401
    assert sorted(json.loads(get("/openapi.json")[2])["paths"])==before_paths
except BaseException:
    if temp and temp.exists(): temp.unlink()
    restore=backup/"restore"
    shutil.copy2(backup/target.name,restore)
    os.replace(restore,target)
    raise
print(json.dumps({"backup":str(backup),"ecs_received_utc":now.isoformat(timespec="seconds"),
                  "digest":digest,"official_http":http_status,"provider_status":advice["status"],
                  "authorized":200,"unauthorized":401,"loopback_host_simulation":404,
                  "public":"not_tested","series_points":len(series),
                  "template_sha":hashlib.sha256(content).hexdigest(),"openapi_paths":len(before_paths)},ensure_ascii=False))
"""


def prepare(path, anchor_lines, expected_archive):
    archive = analyze_archive(path, anchor_lines)
    if archive["csv_sha256"] != expected_archive:
        raise ValueError("Archive does not match the approved BLE recording")
    if not archive.get("quality", {}).get("publishable"):
        raise ValueError("Archive quality gate failed; partial or lossy evidence cannot be published")
    buckets = defaultdict(list)
    for point in archive["analysis"]["points"]:
        buckets[int(point["t"])].append(point)
    def reduce(points, key, aggregate):
        values = [point[key] for point in points if point[key] is not None]
        return round(aggregate(values), 1) if values else None
    series = [[sec, reduce(points, "drop", median), reduce(points, "continuous", max)]
              for sec, points in sorted(buckets.items())]
    if not 2 <= len(series) <= 300 or any(row[0] != idx for idx, row in enumerate(series)):
        raise ValueError("Expected 2–300 consecutive one-second buckets")
    return {"series": series, "summary": {
        "longest_conditional_s": round(archive["analysis"]["longest_conditional_s"], 2),
        "observation_line_met": archive["analysis"]["observation_line_met"], "wear_state_known": False,
    }}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("archive", type=Path)
    parser.add_argument("report", type=Path)
    parser.add_argument("--publish", action="store_true")
    parser.add_argument("--anchor-lines", nargs=2, type=int, required=True)
    parser.add_argument("--archive-sha256", required=True)
    parser.add_argument("--expected-template-sha256")
    parser.add_argument("--ssh-target")
    parser.add_argument("--public-host")
    parser.add_argument("--device-id")
    parser.add_argument("--capture-started-at", type=int)
    parser.add_argument("--remote-root")
    args = parser.parse_args()
    if not re.fullmatch("[0-9a-f]{64}", args.archive_sha256):
        parser.error("Supply the approved CSV SHA-256")
    payload = prepare(args.archive, args.anchor_lines, args.archive_sha256)
    if not args.publish:
        print(json.dumps({"points":len(payload["series"]),"official_input":payload["summary"]}))
        return
    publish_values = (args.expected_template_sha256, args.ssh_target,
                      args.public_host, args.device_id, args.capture_started_at,
                      args.remote_root)
    if not all(publish_values):
        parser.error("Publishing requires all deployment options")
    if not re.fullmatch("[0-9a-f]{64}", args.expected_template_sha256):
        parser.error("Supply the expected template SHA-256")
    if not re.fullmatch(r"[A-Za-z0-9_][A-Za-z0-9_@.:-]*", args.ssh_target):
        parser.error("Invalid SSH target")
    key = os.environ.get("DEEPSEEK_API_KEY")
    if not key:
        parser.error("Set DEEPSEEK_API_KEY for this process")
    payload.update(expected=args.expected_template_sha256, public_host=args.public_host,
                   device_id=args.device_id, capture_started_at=args.capture_started_at,
                   remote_root=args.remote_root, key=key)
    adapter = (CLOUD/"app/services/deepseek_advice.py").read_bytes().decode()
    code = "import sys, base64\nP=json.load(sys.stdin)\n" + REMOTE
    encoded = base64.b64encode((adapter+"\n"+code).encode()).decode()
    command = "python3 -c " + shlex.quote(f"import base64;exec(base64.b64decode('{encoded}'))")
    result = subprocess.run(
        ["ssh","-o","BatchMode=yes","-o","StrictHostKeyChecking=yes","-o","ConnectTimeout=5",args.ssh_target,command],
        input=json.dumps(payload).encode(), capture_output=True, timeout=30,
    )
    if result.returncode:
        parser.exit(1, "Release refused or rolled back; inspect safe server state before retrying.\n")
    report = json.loads(result.stdout)
    args.report.write_text(json.dumps(report,indent=2)+"\n",encoding="utf-8")
    print(json.dumps(report))


if __name__ == "__main__":
    main()
