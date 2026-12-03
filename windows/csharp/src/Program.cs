using System;

namespace FreepassWifi
{
    static class Program
    {
        const string Usage =
            "usage: freepass-wifi {on,off,status}\n"
            + "\n"
            + "  on      start sending the portal consent on each join\n"
            + "  off     stop sending it\n"
            + "  status  show whether it is on";

        static int Main(string[] args)
        {
            if (args.Length == 1)
            {
                switch (args[0])
                {
                    case "on":
                    case "off":
                    case "run":
#if TEST
                        // The test build never touches autostart, the agent or the Wlan registration.
                        return Agent.Fail("disabled in the test build");
#else
                        return args[0] == "on" ? Agent.On() : args[0] == "off" ? Agent.Off() : Agent.Run();
#endif
                    case "status":
                        return Agent.Report();
                    case "-h":
                    case "--help":
                        Console.WriteLine(Usage);
                        return 0;
                }
            }
#if TEST
            if (args.Length > 0)
            {
                int code;
                if (TestHooks.Command(args, out code)) return code;
            }
#endif
            Console.Error.WriteLine(Usage);
            return 2;
        }
    }
}
