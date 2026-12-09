from flask import Flask, jsonify, request, session, redirect, render_template_string
import secrets, os
app=Flask(__name__)
app.secret_key=os.environ.get('LAB_SECRET') or secrets.token_hex(32)
app.config.update(SESSION_COOKIE_HTTPONLY=True, SESSION_COOKIE_SAMESITE='Lax')
ACCOUNTS={'admin01':('AdminLab123!','admin'),'user01':('UserLab123!','user')}
# 10 groups, 5 distinct read-only endpoints each; 4 groups admin-only.
GROUPS={
 'dashboard': ['overview','activity','notifications','summary','health'],
 'profile': ['details','preferences','sessions','devices','history'],
 'products': ['list','detail','search','categories','availability'],
 'orders': ['list','detail','search','tracking','history'],
 'support': ['tickets','detail','faq','categories','status'],
 'reports': ['overview','sales','inventory','monthly','export-preview'],
 'users': ['list','detail','search','roles','activity'],
 'audit': ['events','detail','search','summary','categories'],
 'settings': ['general','security','notifications','integrations','status'],
 'billing': ['overview','invoices','detail','history','payment-preview'],
}
ADMIN_ONLY={'reports','users','audit','settings'}
LOGIN='''<!doctype html><html><title>Lab V2 | Login</title><style>body{font:16px Arial;background:#eef2f6;display:grid;place-items:center;height:90vh}form{background:white;padding:32px;border-radius:12px;width:300px}input,button{display:block;padding:12px;margin:12px 0;width:90%}</style><form method="post"><h1>Pre-assessment Lab</h1><label>Username<input name="username" required></label><label>Password<input name="password" type="password" required></label><button>Sign in</button><p>{{error}}</p></form></html>'''
PAGE='''<!doctype html><html><head><meta charset="utf-8"><title>Lab V2</title><style>body{margin:0;font:15px Arial;color:#203047;background:#f3f6fa}header{background:#16273d;color:white;padding:20px;display:flex;justify-content:space-between}main{display:grid;grid-template-columns:220px 1fr;min-height:80vh}nav{padding:18px;background:white}button,input,select{font:inherit;padding:10px;margin:5px;border:1px solid #becbd9;border-radius:6px;background:white}button{cursor:pointer}nav button{display:block;width:95%;text-align:left}article{padding:24px}section{background:white;padding:20px;border-radius:10px;margin:15px 0}pre{white-space:pre-wrap;background:#17283e;color:white;padding:16px;border-radius:8px}dialog{border:1px solid #aaa;border-radius:10px;padding:20px}button:hover{background:#dce9ff}</style></head><body><header><strong>Pre-assessment Lab V2</strong><span>{{account}} | {{role}}</span><form method="post" action="/logout"><button>Sign out</button></form></header><main><nav><h3>Workspace</h3>{% for g in groups %}<button onclick="openGroup('{{g}}')">{{g|title}}</button>{% endfor %}</nav><article><h1 id="title">Workspace</h1><section id="panel">Choose a module from the menu.</section><h2>Response</h2><pre id="result">No request yet</pre><dialog id="details"><h2>Details</h2><div id="detailContent"></div><button onclick="document.getElementById('details').close()">Close</button></dialog></article></main><script>
const groups={{groups|tojson}};
async function callApi(group,action,params={}){const url='/api/'+group+'/'+action+'?'+new URLSearchParams(params);const response=await fetch(url);const data=await response.json();document.getElementById('result').textContent=JSON.stringify(data,null,2);return data;}
function openGroup(g){document.getElementById('title').textContent=g;const panel=document.getElementById('panel');panel.replaceChildren();const actions=groups[g];callApi(g,actions[0]);for(const a of actions.slice(1)){if(a==='search'){const form=document.createElement('form');const input=document.createElement('input');input.placeholder='Search demo records';input.value='demo';const b=document.createElement('button');b.textContent='Search';form.append(input,b);form.onsubmit=e=>{e.preventDefault();callApi(g,a,{q:input.value});};panel.append(form);}else if(a==='categories'||a==='preferences'){const label=document.createElement('label');label.textContent=a+' ';const s=document.createElement('select');for(const x of ['Choose option','All','Demo']){const o=document.createElement('option');o.textContent=x;s.append(o);}s.onchange=()=>callApi(g,a,{value:s.value});label.append(s);panel.append(label);}else{const b=document.createElement('button');b.textContent=a.replaceAll('-',' ');b.onclick=async()=>{const data=await callApi(g,a,a==='detail'?{id:1}:{});if(a==='detail'){document.getElementById('detailContent').textContent=JSON.stringify(data);document.getElementById('details').showModal();}};panel.append(b);}}}
</script></body></html>'''
@app.route('/',methods=['GET'])
def index():
    if not session.get('account'): return redirect('/login')
    role=session['role']; groups={g:a for g,a in GROUPS.items() if role=='admin' or g not in ADMIN_ONLY}
    return render_template_string(PAGE,account=session['account'],role=role,groups=groups)
@app.route('/login',methods=['GET','POST'])
def login():
    if request.method=='POST':
        name=request.form.get('username',''); entry=ACCOUNTS.get(name)
        if entry and secrets.compare_digest(entry[0],request.form.get('password','')):
            session.clear();session.update(account=name,role=entry[1]);return redirect('/')
        return render_template_string(LOGIN,error='Invalid lab credentials'),401
    return render_template_string(LOGIN,error='')
@app.post('/logout')
def logout():
    session.clear();return redirect('/login')

def make_api(group,action):
    def handler():
        if not session.get('account'):return jsonify(error='Login required'),401
        if group in ADMIN_ONLY and session['role']!='admin':return jsonify(error='Forbidden'),403
        return jsonify(status='success',endpoint=f'{group}/{action}',account=session['account'],role=session['role'],role_tag=request.headers.get('X-Role-Tag'),account_tag=request.headers.get('X-Account-Tag'),run_id=request.headers.get('X-Crawl-Run-ID'),data=[{'id':1,'name':'Demo record'}])
    return handler
for group,actions in GROUPS.items():
    for action in actions:
        app.add_url_rule(f'/api/{group}/{action}',endpoint=f'{group}_{action}',view_func=make_api(group,action),methods=['GET'])
if __name__=='__main__':app.run(host='127.0.0.1',port=5000,debug=False)
