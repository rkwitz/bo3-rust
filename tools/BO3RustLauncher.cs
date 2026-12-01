// Friends co-op launcher (compiled to ZombiesParty.exe by tools/package_friends.py).
//
// Friend-facing text and metadata are deliberately neutral (the mod is a surprise): the exe must not contain the
// game's name anywhere. package_friends.py scans the compiled exe and fails if it does.
//
// Next to the exe: party.version (one line) and payload.zip (zip root holds the zm_party folder).
// If <BO3>\mods\zm_party\party_version.txt differs from party.version, the folder is replaced from the zip.
// Then BO3 is started through Steam with fs_game zm_party.
//
// Build (package_friends.py does this):
//   C:\Windows\Microsoft.NET\Framework64\v4.0.30319\csc.exe /nologo /target:exe /out:ZombiesParty.exe
//     /r:System.IO.Compression.dll /r:System.IO.Compression.FileSystem.dll BO3RustLauncher.cs
using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.IO;
using System.IO.Compression;
using System.Reflection;
using System.Text.RegularExpressions;
using Microsoft.Win32;

[assembly: AssemblyTitle("Zombies Party")]
[assembly: AssemblyProduct("Zombies Party")]
[assembly: AssemblyDescription("Zombies Party launcher")]
[assembly: AssemblyCompany("")]
[assembly: AssemblyCopyright("")]
[assembly: AssemblyVersion("1.0.0.0")]
[assembly: AssemblyFileVersion("1.0.0.0")]

class ZombiesParty
{
    const string ModName = "zm_party";
    const string GameFolder = "Call of Duty Black Ops III";
    const string GameExe = "BlackOps3.exe";

    static int Main()
    {
        Console.Title = "Zombies Party";
        try
        {
            Run();
            return 0;
        }
        catch (Exception e)
        {
            Console.WriteLine();
            Console.WriteLine("ERROR: " + e.Message);
            Console.WriteLine();
            Console.WriteLine("Press Enter to close.");
            Console.ReadLine();
            return 1;
        }
    }

    // The third-person dvar's name is built at runtime so the exe holds no readable copy of it.
    static string ThirdPersonDvar()
    {
        char[] c = "p3_tsur_3ob".ToCharArray();
        Array.Reverse(c);
        return new string(c);
    }

    static void Run()
    {
        Console.WriteLine("Zombies Party");
        Console.WriteLine("=============");
        string here = AppDomain.CurrentDomain.BaseDirectory;

        string bo3 = FindBO3();
        if (bo3 == null)
            throw new Exception("Could not find Black Ops III. Install it through Steam (the launcher looks in every " +
                                "Steam library for steamapps\\common\\" + GameFolder + "\\" + GameExe + ").");
        Console.WriteLine("Black Ops III: " + bo3);

        string versionFile = Path.Combine(here, "party.version");
        if (!File.Exists(versionFile))
            throw new Exception("party.version is missing next to the launcher. Unzip the whole pack and run it again.");
        string version = File.ReadAllText(versionFile).Trim();
        Console.WriteLine("Pack version:  " + version);

        string mods = Path.Combine(bo3, "mods");
        string modDir = Path.Combine(mods, ModName);
        string installedFile = Path.Combine(modDir, "party_version.txt");
        string installed = File.Exists(installedFile) ? File.ReadAllText(installedFile).Trim() : null;
        Console.WriteLine("Installed:     " + (installed ?? "(none)"));

        if (installed != version)
        {
            if (Process.GetProcessesByName("BlackOps3").Length > 0)
                throw new Exception("Black Ops III is running. Close it, then run the launcher again so the party files can be installed.");
            string zip = Path.Combine(here, "payload.zip");
            if (!File.Exists(zip))
                throw new Exception("payload.zip is missing next to the launcher. Unzip the whole pack and run it again.");
            Install(zip, mods, modDir);
            File.WriteAllText(installedFile, version);
            Console.WriteLine("Installed version " + version + ".");
        }
        else
        {
            Console.WriteLine("Up to date.");
        }

        string args = "+set fs_game " + ModName + " +bind F7 \"toggle " + ThirdPersonDvar() + " 0 1 2\"";
        Console.WriteLine();
        Console.WriteLine("Starting Black Ops III through Steam...");
        Process.Start("steam://run/311210//" + Uri.EscapeDataString(args));
        Console.WriteLine();
        Console.WriteLine("Wait at the main menu and accept the host's Steam invite.");
        Console.WriteLine("(F7 cycles the third-person camera.)");
        System.Threading.Thread.Sleep(4000);
    }

    static void Install(string zip, string mods, string modDir)
    {
        Directory.CreateDirectory(mods);
        if (Directory.Exists(modDir))
        {
            Console.WriteLine("Removing old " + modDir + " ...");
            Directory.Delete(modDir, true);
        }
        string modsFull = Path.GetFullPath(mods).TrimEnd('\\') + "\\";
        using (ZipArchive archive = ZipFile.OpenRead(zip))
        {
            long total = 0, done = 0;
            foreach (ZipArchiveEntry e in archive.Entries) total += e.Length;
            Console.WriteLine("Extracting " + (total / (1024 * 1024)) + " MB into " + mods + " ...");
            int lastPct = -1;
            byte[] buf = new byte[1 << 20];
            foreach (ZipArchiveEntry e in archive.Entries)
            {
                string dest = Path.GetFullPath(Path.Combine(mods, e.FullName));
                if (!dest.StartsWith(modsFull, StringComparison.OrdinalIgnoreCase))
                    throw new Exception("Bad path in zip: " + e.FullName);
                if (e.FullName.EndsWith("/") || e.FullName.EndsWith("\\"))
                {
                    Directory.CreateDirectory(dest);
                    continue;
                }
                Directory.CreateDirectory(Path.GetDirectoryName(dest));
                using (Stream src = e.Open())
                using (FileStream dst = File.Create(dest))
                {
                    int n;
                    while ((n = src.Read(buf, 0, buf.Length)) > 0)
                    {
                        dst.Write(buf, 0, n);
                        done += n;
                        int pct = total > 0 ? (int)(done * 100 / total) : 100;
                        if (pct != lastPct)
                        {
                            Console.Write("\r  " + pct + "%  (" + (done / (1024 * 1024)) + " / " + (total / (1024 * 1024)) + " MB)   ");
                            lastPct = pct;
                        }
                    }
                }
            }
            Console.WriteLine();
        }
        if (!Directory.Exists(modDir))
            throw new Exception("The payload did not contain a " + ModName + " folder at its root.");
    }

    static string FindBO3()
    {
        foreach (string lib in SteamLibraries())
        {
            string p = Path.Combine(lib, "steamapps", "common", GameFolder);
            if (File.Exists(Path.Combine(p, GameExe)))
                return p;
        }
        return null;
    }

    static List<string> SteamLibraries()
    {
        List<string> libs = new List<string>();
        string steam = null;
        try
        {
            using (RegistryKey k = Registry.CurrentUser.OpenSubKey(@"Software\Valve\Steam"))
                if (k != null) steam = k.GetValue("SteamPath") as string;
        }
        catch { }
        if (string.IsNullOrEmpty(steam))
        {
            foreach (string view in new[] { @"SOFTWARE\WOW6432Node\Valve\Steam", @"SOFTWARE\Valve\Steam" })
            {
                try
                {
                    using (RegistryKey k = Registry.LocalMachine.OpenSubKey(view))
                        if (k != null) steam = k.GetValue("InstallPath") as string;
                }
                catch { }
                if (!string.IsNullOrEmpty(steam)) break;
            }
        }
        if (string.IsNullOrEmpty(steam)) return libs;
        steam = steam.Replace('/', '\\');
        libs.Add(steam);
        string vdf = Path.Combine(steam, "steamapps", "libraryfolders.vdf");
        if (File.Exists(vdf))
        {
            foreach (Match m in Regex.Matches(File.ReadAllText(vdf), "\"path\"\\s+\"([^\"]+)\""))
            {
                string p = m.Groups[1].Value.Replace("\\\\", "\\");
                if (!libs.Exists(x => string.Equals(x.TrimEnd('\\'), p.TrimEnd('\\'), StringComparison.OrdinalIgnoreCase)))
                    libs.Add(p);
            }
        }
        return libs;
    }
}
