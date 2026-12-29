using System;
using System.IO;
using System.Diagnostics;
using System.Windows.Forms;
class Studio {
 [STAThread] static int Main(string[] args) {
    string dir=AppDomain.CurrentDomain.BaseDirectory;
    bool smoke=Array.IndexOf(args,"--smoke")>=0;
    try {
        var start=new ProcessStartInfo(@"C:\ProgramData\anaconda3\pythonw.exe","-X utf8 -B \""+Path.Combine(dir,"studio.pyw")+"\"");
        start.UseShellExecute=false;
        start.WorkingDirectory=dir;
        if(smoke) start.Arguments+=" --smoke";
        else foreach(string a in args) if(File.Exists(a)) start.Arguments+=" \""+Path.GetFullPath(a)+"\"";
        using(var child=Process.Start(start)){
            child.WaitForExit();
            if(child.ExitCode!=0 && !smoke) MessageBox.Show("Studio exited unexpectedly. Open Classic Tools from the application folder or check the diagnostic log.");
            return child.ExitCode;
        }
    } catch(Exception e) { if(!smoke)MessageBox.Show(e.Message);return 1; }
 }
}
