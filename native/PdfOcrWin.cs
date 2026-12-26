using System;
using System.Collections.Generic;
using System.Text;
using System.Threading.Tasks;
using System.Web.Script.Serialization;
using System.Security.Cryptography;
using System.Runtime.InteropServices;
using System.ComponentModel;
using System.IO;
using Windows.Storage;
using Windows.Storage.Streams;
using Windows.Graphics.Imaging;
using Windows.Globalization;
using Windows.Media.Ocr;
using Windows.Data.Pdf;
class Program
{
    static string stage="startup";
    [StructLayout(LayoutKind.Sequential)] struct BasicLimit {
        public long PerProcessUserTimeLimit,PerJobUserTimeLimit;
        public uint LimitFlags;
        public UIntPtr MinimumWorkingSetSize,MaximumWorkingSetSize;
        public uint ActiveProcessLimit;
        public UIntPtr Affinity;
        public uint PriorityClass,SchedulingClass;
    }
    [StructLayout(LayoutKind.Sequential)] struct IoCounters {
        public ulong ReadOperationCount,WriteOperationCount,OtherOperationCount,ReadTransferCount,WriteTransferCount,OtherTransferCount;
    }
    [StructLayout(LayoutKind.Sequential)] struct ExtendedLimit {
        public BasicLimit Basic;public IoCounters Io;
        public UIntPtr ProcessMemoryLimit,JobMemoryLimit,PeakProcessMemoryUsed,PeakJobMemoryUsed;
    }
    [DllImport("kernel32.dll",SetLastError=true,CharSet=CharSet.Unicode)] static extern IntPtr CreateJobObject(IntPtr attrs,string name);
    [DllImport("kernel32.dll",SetLastError=true)] static extern bool SetInformationJobObject(IntPtr job,int cls,ref ExtendedLimit info,uint len);
    [DllImport("kernel32.dll",SetLastError=true)] static extern bool QueryInformationJobObject(IntPtr job,int cls,out ExtendedLimit info,uint len,IntPtr ret);
    [DllImport("kernel32.dll",SetLastError=true)] static extern bool AssignProcessToJobObject(IntPtr job,IntPtr process);
    [DllImport("kernel32.dll")] static extern IntPtr GetCurrentProcess();
    static IntPtr job;static ulong limitBytes=536870912;
    static ExtendedLimit JobLimits() {
        ExtendedLimit q;
        if(!QueryInformationJobObject(job,9,out q,(uint)Marshal.SizeOf(typeof(ExtendedLimit)),IntPtr.Zero))throw new Win32Exception(Marshal.GetLastWin32Error());
        return q;
    }
    static void BoundProcess() {
        stage="memory-job";
        job=CreateJobObject(IntPtr.Zero,null);
        if(job==IntPtr.Zero)throw new Win32Exception(Marshal.GetLastWin32Error());
        ExtendedLimit e=new ExtendedLimit();e.Basic.LimitFlags=0x100|0x200|0x8; e.Basic.ActiveProcessLimit=1;
        e.ProcessMemoryLimit=new UIntPtr(limitBytes);e.JobMemoryLimit=new UIntPtr(limitBytes);
        if(!SetInformationJobObject(job,9,ref e,(uint)Marshal.SizeOf(typeof(ExtendedLimit))))throw new Win32Exception(Marshal.GetLastWin32Error());
        if(!AssignProcessToJobObject(job,GetCurrentProcess()))throw new Win32Exception(Marshal.GetLastWin32Error());
        var q=JobLimits();
        if((q.Basic.LimitFlags&(0x100|0x200|0x8))!=(0x100|0x200|0x8)||q.ProcessMemoryLimit.ToUInt64()!=limitBytes||q.JobMemoryLimit.ToUInt64()!=limitBytes||q.Basic.ActiveProcessLimit!=1)throw new InvalidOperationException("job limit readback");
    }
    static int Main(string[] args) {
        Console.OutputEncoding=new UTF8Encoding(false);
        int first,last;
        if(args.Length!=3 || !int.TryParse(args[1],out first)||!int.TryParse(args[2],out last)|| first<1||last<first||last-first+1>3||last>32){Console.Error.WriteLine("explicit page bounds required");return 2;}
        try {
            BoundProcess();var result=Read(args[0],first,last).GetAwaiter().GetResult();
            Console.WriteLine(new JavaScriptSerializer{MaxJsonLength=1024*1024}.Serialize(result));return 0;
        } catch(Exception e){Console.Error.WriteLine("PDF OCR failed: "+stage+" "+e.GetType().Name+" HRESULT="+e.HResult.ToString("X8"));return 3;}
    }
    static string Hash(byte[] b) {using(var h=SHA256.Create()){return BitConverter.ToString(h.ComputeHash(b)).Replace("-","").ToLowerInvariant();}}
    static async Task<object> Read(string path,int first,int last) {
        stage="bounded input";long size=new FileInfo(path).Length;if(size<64||size>4*1024*1024)throw new InvalidOperationException("PDF size");stage="StorageFile";var file=await StorageFile.GetFileFromPathAsync(path);
        stage="PdfDocument.LoadFromFileAsync";var doc=await PdfDocument.LoadFromFileAsync(file);
        if(doc.IsPasswordProtected||doc.PageCount==0||doc.PageCount>32||last>doc.PageCount)throw new InvalidOperationException("page scope");
        stage="OCR engine";var engine=OcrEngine.TryCreateFromLanguage(new Language("zh-Hans-CN"));
        if(engine==null)throw new InvalidOperationException("OCR language unavailable");
        var pages=new List<object>();long totalPixels=0;
        for(int number=first;number<=last;number++){
            stage="PdfDocument.GetPage";using(var page=doc.GetPage((uint)(number-1))) {
                double pw=page.Size.Width,ph=page.Size.Height;
                if(double.IsNaN(pw)||double.IsNaN(ph)||double.IsInfinity(pw)||double.IsInfinity(ph)||pw<32||ph<32||pw>2000||ph>2000)throw new InvalidOperationException("page size");
                double scale=Math.Min(1000.0/Math.Max(pw,ph),Math.Sqrt(900000.0/(pw*ph)));
                uint width=(uint)Math.Floor(pw*scale),height=(uint)Math.Floor(ph*scale);
                if(width==0||height==0||width>2048||height>2048||width*height>2100000)throw new InvalidOperationException("raster size");
                
                using(var stream=new InMemoryRandomAccessStream()) {
                    var opt=new PdfPageRenderOptions{DestinationWidth=width,DestinationHeight=height,BitmapEncoderId=BitmapEncoder.PngEncoderId};
                    stage="PdfPage.RenderToStreamAsync";await page.RenderToStreamAsync(stream,opt);
                    if(stream.Size==0||stream.Size>8*1024*1024)throw new InvalidOperationException("render size");
                    stream.Seek(0);byte[] renderBytes=new byte[(int)stream.Size];
                    stage="read raster bytes";using(var reader=new DataReader(stream.GetInputStreamAt(0))){
                        if(await reader.LoadAsync((uint)renderBytes.Length)!=(uint)renderBytes.Length)throw new InvalidOperationException("incomplete render");
                        reader.ReadBytes(renderBytes);
                    }
                    stage="BitmapDecoder";stream.Seek(0);var decoder=await BitmapDecoder.CreateAsync(stream);
                    stage="actual raster dimensions";uint actualWidth=decoder.PixelWidth,actualHeight=decoder.PixelHeight;if(actualWidth==0||actualHeight==0||actualWidth>2048||actualHeight>2048||(long)actualWidth*actualHeight>2100000)throw new InvalidOperationException("raster dimensions");totalPixels+=(long)actualWidth*actualHeight;if(totalPixels>6000000)throw new InvalidOperationException("total raster cap");
                    using(var bitmap=await decoder.GetSoftwareBitmapAsync()){
                        stage="OCR RecognizeAsync";var result=await engine.RecognizeAsync(bitmap);
                        var lines=new List<object>();
                        if(result.Lines.Count>64)throw new InvalidOperationException("line bound");
                        foreach(var line in result.Lines){
                            var words=new List<object>();
                            if(line.Words.Count>64||line.Text.Length>256)throw new InvalidOperationException("line bound");
                            foreach(var word in line.Words){
                                var b=word.BoundingRect;words.Add(new {text=word.Text,box=new double[]{b.X,b.Y,b.Width,b.Height}});
                            }
                            lines.Add(new {text=line.Text,words=words});
                        }
                        pages.Add(new {page=number,pageWidth=pw,pageHeight=ph,requestedWidth=width,requestedHeight=height,width=actualWidth,height=actualHeight,render_sha256=Hash(renderBytes),render_bytes=renderBytes.Length,lines=lines});
                    }
                }
            }
        }
        return new {engine="Windows.Data.Pdf+Windows.Media.Ocr",language="zh-Hans-CN",confidenceAvailable=false,pageCount=doc.PageCount,first=first,last=last,totalPixels=totalPixels,processMemoryLimitBytes=limitBytes,peakProcessMemoryBytes=JobLimits().PeakProcessMemoryUsed.ToUInt64(),pages=pages};
    }
}
