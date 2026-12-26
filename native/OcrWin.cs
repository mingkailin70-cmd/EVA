using System;
using System.Collections.Generic;
using System.Text;
using System.Threading.Tasks;
using System.Web.Script.Serialization;
using Windows.Storage;
using Windows.Graphics.Imaging;
using Windows.Globalization;
using Windows.Media.Ocr;
class Program
{
    static int Main(string[] args) {
        Console.OutputEncoding=new UTF8Encoding(false);
        if(args.Length!=1){Console.Error.WriteLine("expected bounded PNG input");return 2;}
        try {
            var result=Read(args[0]).GetAwaiter().GetResult();
            Console.WriteLine(new JavaScriptSerializer{MaxJsonLength=1024*1024}.Serialize(result));return 0;
        } catch(Exception e){Console.Error.WriteLine("OCR failed: "+e.GetType().Name);return 3;}
    }
    static async Task<object> Read(string path) {
        var file=await StorageFile.GetFileFromPathAsync(path);
        using(var stream=await file.OpenAsync(FileAccessMode.Read)){
            var decoder=await BitmapDecoder.CreateAsync(stream);
            if(decoder.PixelWidth==0||decoder.PixelHeight==0||decoder.PixelWidth>2048||decoder.PixelHeight>2048||decoder.PixelWidth*decoder.PixelHeight>2100000)throw new InvalidOperationException();
            using(var bitmap=await decoder.GetSoftwareBitmapAsync()){
                var engine=OcrEngine.TryCreateFromLanguage(new Language("zh-Hans-CN"));
                if(engine==null)throw new InvalidOperationException("OCR language unavailable");
                var result=await engine.RecognizeAsync(bitmap);
                var lines=new List<object>();
                if(result.Lines.Count>64)throw new InvalidOperationException("too many lines");
                foreach(var line in result.Lines){
                    var words=new List<object>();
                    if(line.Words.Count>64||line.Text.Length>256)throw new InvalidOperationException("line bound");
                    foreach(var word in line.Words){
                        var b=word.BoundingRect;
                        words.Add(new {text=word.Text,box=new double[]{b.X,b.Y,b.Width,b.Height}});
                    }
                    lines.Add(new {text=line.Text,words=words});
                }
                return new {engine="Windows.Media.Ocr",language="zh-Hans-CN",width=decoder.PixelWidth,height=decoder.PixelHeight,angle=result.TextAngle,confidenceAvailable=false,lines=lines};
            }
        }
    }
}
