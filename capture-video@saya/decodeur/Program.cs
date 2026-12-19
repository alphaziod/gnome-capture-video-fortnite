// Usage: decodeur <replay> -> one "<account id>\t<0|1>" line per lobby player, 1 = bot. Read-only.
// Map NPCs are also flagged as bots by the game, but have no account id: they are left out.
using Unreal.Core;
using Unreal.Core.Models;
using Unreal.Core.Models.Enums;

var replay = new SafeReader().ReadReplay(args[0]);
foreach (var player in replay.PlayerData ?? [])
    if (player.PlayerId is { Length: 32 } id)
        Console.WriteLine($"{id.ToLowerInvariant()}\t{(player.IsBot == true ? 1 : 0)}");

// FortniteReplayReader 3.2.0 loops forever when a damaged packet announces billions of exports: it keeps
// going although the archive is already in error. Same method as upstream, plus the IsError checks.
// Seen on the 2026-12-18 19:46 match.
class SafeReader() : FortniteReplayReader.ReplayReader(null, ParseMode.Minimal)
{
    public override void ReceiveNetFieldExportsCompat(FBitArchive archive)
    {
        var count = archive.ReadUInt32();
        for (uint i = 0; i < count && !archive.IsError; i++)
        {
            var index = archive.ReadIntPacked();
            NetFieldExportGroup? group;
            if (archive.ReadBit())
            {
                var path = archive.ReadFString();
                var length = archive.ReadUInt32();
                if (archive.IsError)
                    return;
                if (!_netGuidCache.NetFieldExportGroupMap.TryGetValue(path, out group))
                {
                    group = new NetFieldExportGroup
                    {
                        PathName = path, PathNameIndex = index,
                        NetFieldExportsLength = length, NetFieldExports = new NetFieldExport[length]
                    };
                    _netGuidCache.AddToExportGroupMap(path, group);
                }
            }
            else
                group = _netGuidCache.GetNetFieldExportGroupFromIndex(index);

            var field = ReadNetFieldExport(archive);
            if (!archive.IsError && group != null && field is not null && group.IsValidIndex(field.Handle))
                group.NetFieldExports[field.Handle] = field;
        }
    }
}
