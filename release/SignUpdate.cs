using System;
using System.IO;
using System.Security.Cryptography;
using System.Text;

internal static class SignUpdate
{
    private static int Main(string[] args)
    {
        try
        {
            if (args.Length != 3 && args.Length != 4) throw new ArgumentException("Expected key, public key or payload, and signature paths.");
            using (var rsa = new RSACryptoServiceProvider(3072, new CspParameters(24)))
            {
                rsa.PersistKeyInCsp = false;
                if (args[0] == "create" && args.Length == 3)
                {
                    if (File.Exists(args[1]) || File.Exists(args[2])) throw new IOException("Signing key already exists.");
                    byte[] xml = Encoding.UTF8.GetBytes(rsa.ToXmlString(true));
                    try
                    {
                        File.WriteAllBytes(args[1], ProtectedData.Protect(xml, null, DataProtectionScope.CurrentUser));
                        File.WriteAllText(args[2], rsa.ToXmlString(false));
                    }
                    finally { Array.Clear(xml, 0, xml.Length); }
                }
                else if (args[0] == "sign" && args.Length == 4)
                {
                    byte[] xml = ProtectedData.Unprotect(File.ReadAllBytes(args[1]), null, DataProtectionScope.CurrentUser);
                    try
                    {
                        rsa.FromXmlString(Encoding.UTF8.GetString(xml));
                        var signature = rsa.SignData(File.ReadAllBytes(args[2]), CryptoConfig.MapNameToOID("SHA256"));
                        File.WriteAllBytes(args[3], signature);
                    }
                    finally { Array.Clear(xml, 0, xml.Length); }
                }
                else throw new ArgumentException("Unknown signing command.");
            }
            return 0;
        }
        catch (Exception error) { Console.Error.WriteLine(error.Message); return 1; }
    }
}
