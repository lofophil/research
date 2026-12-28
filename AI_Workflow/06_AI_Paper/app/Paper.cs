using System;
using System.Drawing;
using System.Diagnostics;
using System.IO;
using System.Text;
using System.Threading.Tasks;
using System.Windows.Forms;
using Microsoft.Web.WebView2.Core;
using Microsoft.Web.WebView2.WinForms;
class Paper: Form {
    WebView2 view=new WebView2();
    static string dir=AppDomain.CurrentDomain.BaseDirectory;
    static string root=Path.GetFullPath(Path.Combine(dir,@"..\..\"));
    static bool test;
    static string page=new Uri(Path.Combine(dir,"index.html")).AbsoluteUri;
    static string Python() {
        // AIWF_PYTHON, then the usual place, then the first Python on PATH
        var own=Environment.GetEnvironmentVariable("AIWF_PYTHON");
        if(!string.IsNullOrEmpty(own))return own;
        var usual=Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.CommonApplicationData),@"miniconda3\python.exe");
        return File.Exists(usual)?usual:"python.exe";
    }
    static string Worker(string req) {
        if(req.Length>65536)throw new InvalidDataException();
        var si=new ProcessStartInfo(Python(),"-I -B 06_AI_Paper\\engine\\paper_ui.py");
        si.UseShellExecute=false;si.CreateNoWindow=true;si.WorkingDirectory=root;
        si.RedirectStandardInput=true;si.RedirectStandardOutput=true;si.RedirectStandardError=true;
        using(var p=Process.Start(si)){
            byte[] data=Encoding.UTF8.GetBytes(req);
            p.StandardInput.BaseStream.Write(data,0,data.Length);p.StandardInput.Close();
            var answer=p.StandardOutput.ReadToEndAsync();
            var error=p.StandardError.ReadToEndAsync();
            if(!p.WaitForExit(1850000)){p.Kill();throw new TimeoutException();}
            if(p.ExitCode!=0||answer.Result.Length==0)throw new InvalidOperationException();
            return answer.Result;
        }
    }
    Paper(){
        Text="AI Paper   ·   科研论文工作流";
        Icon=Icon.ExtractAssociatedIcon(Application.ExecutablePath);
        MinimumSize=new Size(1030,730);Size=new Size(1430,934);StartPosition=FormStartPosition.CenterScreen;
        view.Dock=DockStyle.Fill;Controls.Add(view);
        if(test){ShowInTaskbar=false;Opacity=0;StartPosition=FormStartPosition.Manual;Location=new Point(-5000,-5000);}
        Shown+=async (o,a)=>{
          try {
            var options=new CoreWebView2EnvironmentOptions("--disable-background-networking --disable-component-update --disable-sync");
            var env=await CoreWebView2Environment.CreateAsync(null,Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData),"AI_Paper","View"),options);
            await view.EnsureCoreWebView2Async(env);
            var web=view.CoreWebView2;
            web.Settings.AreDefaultContextMenusEnabled=false;web.Settings.AreDevToolsEnabled=false;
            web.Settings.AreHostObjectsAllowed=false;web.Settings.IsStatusBarEnabled=false;
            web.NewWindowRequested+=(s,e)=>e.Handled=true;
            web.NavigationStarting+=(s,e)=>e.Cancel=e.Uri!=page;
            web.PermissionRequested+=(s,e)=>e.State=CoreWebView2PermissionState.Deny;
            web.WebMessageReceived+=async(s,e)=>{
                if(e.Source!=page)return;
                var req=e.WebMessageAsJson;
                string reply;
                try{reply=await Task.Run(()=>Worker(req));}
                catch(Exception){reply="{\"error\":\"Python Worker connection failed\"}";}
                if(!IsDisposed)web.PostWebMessageAsJson(reply);
            };
            web.Navigate(page);
            if(test){
                for(int i=0;i<80;i++){
                    await Task.Delay(200);
                    if(await web.ExecuteScriptAsync("document.body.dataset.ready")== "\"yes\"")break;
                }
                string result=await web.ExecuteScriptAsync("selfTest()");
                File.WriteAllText(Path.Combine(dir,"ui-test.json"),result);
                string[] pages=new string[]{"home","roles","accounts","settings"};
                foreach(string pg in pages){
                    await web.ExecuteScriptAsync("go('"+pg+"')");
                    await Task.Delay(600);
                    using(var f=File.Create(Path.Combine(dir,"shot-"+pg+".png")))await web.CapturePreviewAsync(CoreWebView2CapturePreviewImageFormat.Png,f);
                }
                string first=await web.ExecuteScriptAsync("D&&D.runs.length?D.runs[0].id:''");
                if(first.Length>2){
                    await web.ExecuteScriptAsync("go('run',"+first+")");
                    await Task.Delay(3500);
                    using(var f=File.Create(Path.Combine(dir,"shot-run.png")))await web.CapturePreviewAsync(CoreWebView2CapturePreviewImageFormat.Png,f);
                }
                if(!result.Contains("\"passed\":true"))Environment.ExitCode=1;
                Close();
            }
          }catch(Exception ex){
            if(test)File.WriteAllText(Path.Combine(dir,"ui-error.txt"),ex.ToString());
            else MessageBox.Show(ex.Message,"AI Paper");
            Environment.ExitCode=2;Close();
          }
        };
    }
    [System.Runtime.InteropServices.DllImport("user32.dll")]static extern bool SetProcessDPIAware();
    [STAThread]static void Main(string[] args){
        SetProcessDPIAware();test=args.Length==1 && args[0]=="--test";
        Application.EnableVisualStyles();Application.Run(new Paper());
    }
}
