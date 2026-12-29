using System;
using System.Diagnostics;
using System.IO;
using System.Windows.Forms;
class Classic {
 [STAThread] static int Main(string[] args) {
    string dir=AppDomain.CurrentDomain.BaseDirectory;
    string file=Path.GetFullPath(Path.Combine(dir,@"..\filecenter_gui.pyw"));
    bool smoke=Array.IndexOf(args,"--smoke")>=0;
    var start=new ProcessStartInfo(@"C:\ProgramData\anaconda3\pythonw.exe","-X utf8 -B \""+file+"\"");
    start.UseShellExecute=false;
    start.WorkingDirectory=dir;
    start.EnvironmentVariables["FILECENTER_CLASSIC"]="1";
    if(smoke) start.Arguments+=" --smoke";
    else foreach(string a in args) if(File.Exists(a)||Directory.Exists(a)) start.Arguments+=" \""+Path.GetFullPath(a).TrimEnd('\\')+"\"";
    try {
        using(var child=Process.Start(start)){
            child.WaitForExit();
            if(child.ExitCode!=0 && !smoke)MessageBox.Show("Classic tools could not start.");
            return child.ExitCode;
        }
    }catch(Exception e){if(!smoke)MessageBox.Show(e.Message);return 1;}
 }
}
