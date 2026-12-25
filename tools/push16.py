#!/usr/bin/env python3
# 16 路并发把画图模式的图传到 yun_file。
# 做法：插件导出这份稿子的图（fs 里留一份 zip）-> 每张图并发传成 GitHub blob -> 一次性提交到 main。
# 令牌在运行时手动粘贴，只放在内存里，不写进任何文件。
import base64, concurrent.futures as cf, getpass, io, json, sys, time, urllib.error, urllib.parse, urllib.request, zipfile

OWNER, REPO, BRANCH = 'hehaiwei1234-glitch', 'yun_file', 'main'
DRAMA = '凡人修仙传_大晋篇'
KEYWORD = sys.argv[1] if len(sys.argv) > 1 else '斗法模式测试V1'
DEST = '临时下载/画图模式_' + KEYWORD
FS_ZIP = '/root/rivermind-fs/画图模式_' + KEYWORD + '.zip'
PLUGIN = 'http://127.0.0.1:18188/h3_autodrama_v1/api/'
API = f'https://api.github.com/repos/{OWNER}/{REPO}/'
WORKERS = 16

# 1. 从插件导出图
view = json.load(urllib.request.urlopen(PLUGIN + 'draw', timeout=120))
tasks = [t for t in view['tasks'] if t['kind'] == 'episode' and KEYWORD in t['episode']]
if not tasks:
    sys.exit('画图模式里找不到这份稿子：' + KEYWORD)
task = tasks[-1]
print(f"画图任务：{task['status']}，画好 {task['done']}/{task['total']}，没画出来 {task.get('failed', 0)}", flush=True)
if task['status'] in ('pending', 'running'):
    sys.exit('还在画，画完再传。')
data = urllib.request.urlopen(PLUGIN + 'draw/export?' + urllib.parse.urlencode({'drama': DRAMA, 'episode': task['episode']}), timeout=600).read()
open(FS_ZIP, 'wb').write(data)
zf = zipfile.ZipFile(io.BytesIO(data))
files = {n: zf.read(n) for n in zf.namelist()}
manifest = json.loads(files['manifest.json'])
sizes = sorted({(i['width'], i['height']) for i in manifest['images']})
print(f"导出 {len(manifest['images'])} 张图，尺寸 {sizes}，共 {len(data) / 1e6:.0f} MB；fs 里也放了一份：{FS_ZIP}", flush=True)

# 2. 令牌
token = getpass.getpass('粘贴 GitHub 令牌（看不见是正常的），按回车：').strip()
HEAD = {'Authorization': 'Bearer ' + token, 'Accept': 'application/vnd.github+json',
        'X-GitHub-Api-Version': '2022-11-28', 'User-Agent': 'h3-push16', 'Content-Type': 'application/json'}


def call(method, path, body=None, tries=8, timeout=600):
    err = ''
    for i in range(tries):
        try:
            url = API + path if path else API.rstrip('/')  # GitHub 的接口地址末尾不能带斜杠
            req = urllib.request.Request(url, data=None if body is None else json.dumps(body).encode(), headers=HEAD, method=method)
            with urllib.request.urlopen(req, timeout=timeout) as r:
                return json.loads(r.read() or b'{}')
        except urllib.error.HTTPError as e:
            err = f'{e.code} {e.read().decode(errors="replace")[:200]}'
            if e.code == 401:
                sys.exit('GitHub 不认这个令牌（令牌错了或过期了）：' + err)
            if e.code == 404:
                sys.exit('GitHub 说找不到（令牌没有 yun_file 的写权限时也会这样）：' + err)
            if e.code == 403 and 'rate limit' not in err.lower():
                sys.exit('令牌没有写 yun_file 的权限（Contents 要设成 Read and write）：' + err)
            wait = 60 if e.code in (403, 429) else min(30, 2 ** i)
        except Exception as e:  # 网络慢、断线：等一下重试
            err, wait = str(e), min(30, 2 ** i)
        if i + 1 < tries:
            time.sleep(wait)
    raise RuntimeError(err)


call('GET', '')  # 先确认令牌能用
print('令牌可以用，开始 16 路并发上传……', flush=True)

# 3. 并发传图
names = sorted(files)
total = sum(len(files[n]) for n in names)
shas, sent, start = {}, 0, time.time()


def upload(name):
    t0 = time.time()
    blob = call('POST', 'git/blobs', {'content': base64.b64encode(files[name]).decode(), 'encoding': 'base64'})
    return name, blob['sha'], time.time() - t0


with cf.ThreadPoolExecutor(WORKERS) as pool:
    for fut in cf.as_completed([pool.submit(upload, n) for n in names]):
        name, sha, took = fut.result()
        shas[name] = sha
        sent += len(files[name])
        speed = sent / 1e6 / max(time.time() - start, 0.1)
        print(f'  {len(shas)}/{len(names)}  {name}  {len(files[name]) / 1e6:.1f}MB  {took:.0f}秒  合计 {speed:.2f}MB/秒', flush=True)

# 4. 一次性提交
for attempt in range(5):
    head = call('GET', f'git/ref/heads/{BRANCH}')['object']['sha']
    base = call('GET', f'git/commits/{head}')['tree']['sha']
    tree = call('POST', 'git/trees', {'base_tree': base, 'tree': [
        {'path': f'{DEST}/{n}', 'mode': '100644', 'type': 'blob', 'sha': shas[n]} for n in names]})
    commit = call('POST', 'git/commits', {'message': f'临时下载：画图模式 {KEYWORD} 的图（16路并发上传）', 'tree': tree['sha'], 'parents': [head]})
    try:
        call('PATCH', f'git/refs/heads/{BRANCH}', {'sha': commit['sha']}, tries=1)
        break
    except RuntimeError as e:
        print('仓库刚好有别的更新，重新提交一次：', e, flush=True)
        time.sleep(3)
else:
    sys.exit('提交没成功，请再运行一次。')

print(f'=== 上传成功，用时 {time.time() - start:.0f} 秒 ===')
print('打开看图：https://github.com/' + f'{OWNER}/{REPO}/tree/{BRANCH}/' + urllib.parse.quote(DEST))
