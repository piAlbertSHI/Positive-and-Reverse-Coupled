param([Parameter(Mandatory=$true)][string]$Repository)
$ErrorActionPreference='Stop'
$Repository=(Resolve-Path -LiteralPath $Repository).Path
$destination=Join-Path $Repository 'outputs_storage_audit\shared_inventory_ablation_20261117'
$receipt=Join-Path $destination 'storage_receipt.json'
if(Test-Path -LiteralPath $receipt){throw 'Never overwrite an evidence receipt'}
$roots=@('<local-path>',
    '<local-path>',
    '<local-path>',
    '<local-path>')
$active=@(Get-CimInstance Win32_Process -Filter "Name='MATLAB.exe' OR Name='matlab.exe'" |
    Where-Object {$_.CommandLine -like '*Run_HeatDriveECC_SharedInventoryAblation*'})
if($active.Count -gt 0){throw 'The actual ablation program must exit before evidence registration'}
$records=[System.Collections.Generic.List[object]]::new()
$copies=[System.Collections.Generic.List[object]]::new()
foreach($root in $roots){
    $item=Get-Item -LiteralPath $root
    if($item.Attributes -band [IO.FileAttributes]::ReparsePoint){throw 'Experiment root cannot be a reparse point'}
    $absolute=$item.FullName.TrimEnd('\')
    foreach($file in Get-ChildItem -LiteralPath $absolute -Recurse -File){
        if($file.Attributes -band [IO.FileAttributes]::ReparsePoint){throw 'Unexpected linked experiment file'}
        if(-not $file.FullName.StartsWith($absolute+'\',[StringComparison]::OrdinalIgnoreCase)){throw 'Out of scope'}
        $relative=$file.FullName.Substring($absolute.Length+1)
        $class='B';$role='Completed or failed execution evidence; actual paired experiment'
        if($relative -match '^(cache|codegen)\\'){
            $class='C';$role='Regenerable cache, classified only; not deleted in this round'
        }elseif($file.Extension -in @('.ssc','.slx') -or $file.Name -in @('cold_public_targets.mat','CV_options.mat')){
            $class='A';$role='Required isolated model, compiled library, parameter or public initialization recipe'
        }elseif($file.Name -like '*CV_observations.mat'){
            $class='B';$role='Single same-run disjoint native/workspace/source group; different physical arms are not duplicates'
        }
        $hash=(Get-FileHash -LiteralPath $file.FullName -Algorithm SHA256).Hash
        $records.Add([pscustomobject]@{Path=$file.FullName;Bytes=$file.Length;SHA256=$hash;Class=$class;Role=$role;
            Owner='Agent5 current chat';Action='retained';Experiment=$item.Name})
        if($class -ne 'C' -and $file.Length -lt 100KB -and $file.Extension -in @('.json','.jsonl')){
            $target=Join-Path (Join-Path (Join-Path $destination 'execution_metadata') $item.Name) $relative
            if(Test-Path -LiteralPath $target){throw 'Never replace archived metadata'}
            New-Item -ItemType Directory -Path (Split-Path -Parent $target) -Force | Out-Null
            Copy-Item -LiteralPath $file.FullName -Destination $target
            if((Get-FileHash -LiteralPath $target -Algorithm SHA256).Hash -ne $hash){throw 'Metadata archive changed bytes'}
            $copies.Add([pscustomobject]@{Source=$file.FullName;Archive=$target;SHA256=$hash;Bytes=$file.Length})
        }
    }
    $log=$root+'_matlab.log'
    $f=Get-Item -LiteralPath $log
    $hash=(Get-FileHash -LiteralPath $log -Algorithm SHA256).Hash
    $target=Join-Path (Join-Path $destination 'execution_metadata') $f.Name
    if(Test-Path -LiteralPath $target){throw 'Never replace an archived console log'}
    Copy-Item -LiteralPath $log -Destination $target
    if((Get-FileHash -LiteralPath $target -Algorithm SHA256).Hash -ne $hash){throw 'Console log archive changed bytes'}
    $records.Add([pscustomobject]@{Path=$f.FullName;Bytes=$f.Length;SHA256=$hash;Class='B';
        Role='Original terminal log including failed-entry diagnostics';Owner='Agent5 current chat';Action='retained';Experiment=$item.Name})
    $copies.Add([pscustomobject]@{Source=$log;Archive=$target;SHA256=$hash;Bytes=$f.Length})
}
$classification=Join-Path $destination 'storage_classification.csv'
$records | Export-Csv -LiteralPath $classification -NoTypeInformation -Encoding utf8
$groups=@($records | Group-Object Class | ForEach-Object {
    [pscustomobject]@{Class=$_.Name;Files=$_.Count;Bytes=($_.Group|Measure-Object Bytes -Sum).Sum}})
$duplicates=@($records | Group-Object SHA256 | Where-Object {$_.Count -gt 1} | ForEach-Object {
    [pscustomobject]@{SHA256=$_.Name;Paths=@($_.Group.Path);DeletionAuthorized=$false;
        Reason='Byte-identical group only; code/recipe copies remain retained and no deletion was requested by this registration'}})
$result=[ordered]@{schema='agent5_inventory_ablation_storage_receipt_v1';GeneratedAt=(Get-Date).ToString('o');
    ScopeRoots=$roots;ScopeIncludesNoOtherWorktrees=$true;Files=$records.ToArray();ClassTotals=$groups;
    MetadataArchives=$copies.ToArray();ByteIdenticalGroups=$duplicates;classification_sha256=(Get-FileHash -LiteralPath $classification).Hash;
    BytesDeleted=0;FilesDeleted=0;LargeMATCopied=0;NewCheckpointCount=0;
    CriticalEvidenceStillStoredOncePerPhysicalArm=$true;OtherMATLABProcessesUntouched=$true}
$result|ConvertTo-Json -Depth 12|Set-Content -LiteralPath $receipt -Encoding utf8
[pscustomobject]@{receipt=$receipt;files=$records.Count;bytes=($records|Measure-Object Bytes -Sum).Sum;
    class_totals=$groups;archived_metadata_bytes=($copies|Measure-Object Bytes -Sum).Sum;released_bytes=0}|ConvertTo-Json -Depth 4
