# Blender 與 Unity 服裝材質比對

把 Blender 的衣服材質和貼圖帶到 Unity，再從視窗選衣服、套用材質。需要近拍時，可以另行補回布摺裡的反光。已在 Windows 的 Blender 5.2.1 與 Unity 2022.3.22f1 Built-in 實測。衣服的模型請先匯入 Unity。

[下載 Blender 外掛](https://github.com/bsjdvxd-bit/wardrobe-material-bridge/raw/refs/heads/main/wardrobe-bridge-blender.zip) · [下載 Unity 安裝包](https://github.com/bsjdvxd-bit/wardrobe-material-bridge/raw/refs/heads/main/wardrobe-bridge-unity.unitypackage) · [下載練習布樣](https://github.com/bsjdvxd-bit/wardrobe-material-bridge/raw/refs/heads/main/examples/striped-swatch.zip)

![同件上衣的腰部，依序為 Blender 原材質、Unity 修正前、Unity 套用布摺修正後](docs/fold-waist.png)

## 第一次用，先試條紋布樣

1. 開啟 Unity Built-in 專案，雙擊下載的 `wardrobe-bridge-unity.unitypackage`，選 **Import**。在 Hierarchy 按右鍵，選 **3D Object → Plane**。
2. 解壓縮「練習布樣」。在 Unity 開 **Tools → Wardrobe Bridge → Material Review**，按 **選擇 wardrobe_manifest.json**，選布樣資料夾裡同名的檔案。下一個視窗直接選目前的 **Assets** 即可。
3. 把 Hierarchy 的 **Plane** 拖到 **場景中的衣服**。布樣只有一個材質，視窗會自動帶入。按 **套用到這個材質欄**，從平面上方看見條紋就成功了。Ctrl+Z 可還原。

## 換成自己的衣服

1. 在 Blender 的 **Preferences → Add-ons → Install from Disk** 選下載的 Blender 外掛 ZIP，啟用 Wardrobe Bridge。ZIP 保持壓縮即可安裝。
2. 在 3D 視窗選衣服，按 **N → Wardrobe**。確認面板顯示的網格數，選輸出位置，按 **匯出服裝材質**。完成後按 **開啟資料夾** 就能找到 Unity 要用的清單。一般衣服可沿用預設值，自訂印花設定檔放在進階選項。
3. 回到 Unity，照布樣的流程匯入清單並拖入場景裡的衣服。多材質的衣服可以依序選擇「替換哪個材質欄」與「本次匯入結果」，每次按套用只更新一欄。使用相同輸出名稱匯入另一件衣服時，請另選新的 Assets 子資料夾。

### 近拍時的布摺陰影

在 Unity 視窗展開 **選用　改善近拍的布摺陰影**，確認主方向光。可依畫面選擇其一，也可兩項都套用。

| 看到的問題 | 操作 | 影響範圍 |
| --- | --- | --- |
| 投影邊緣糊掉 | 套用服裝近拍陰影設定 | 整盞燈使用硬陰影、4096 解析度、Bias 0.015、Normal Bias 0.05。 |
| 摺痕深處連成一塊黑色 | 產生並套用陰影副本 | 為這件衣服建立新的網格與材質副本，預設取樣 64 次並寫入 UV4。網格需要 Read/Write，已有其他 UV4 資料會收到提示。 |

兩項都可分別用 Ctrl+Z 還原場景設定。布摺補光適用於 TextilePrint 材質的淺色不透明衣服、固定姿勢、單一主方向光與 Built-in Forward。可以移動鏡頭，換姿勢或光向則需重新取樣。若場景已烘焙間接光，請留意布料可能重複受光。動畫、URP 與 HDRP 尚未驗證。

## 實測結果

衣服來自 01musume（灵依musume）的 83 號服裝，比對參考為 Blender 工作檔 `Summer.blend`。兩個引擎使用相同的三角面、姿勢、正交鏡位和主光方向。正面和斜側面各用一組照明，輪廓交集占聯集均為 99.7%。表內為 0–255 色階上的 RGB 平均絕對誤差，越低越接近 Blender。每個數字都排除了輪廓邊緣。腰部取 500 × 500 原圖中的同一矩形，左上 (135, 292)，右下 (339, 402)，僅計算服裝內部。[服裝作者](https://www.aplaybox.com/u/444529264)

| Unity 操作 | 正面整件 | 正面腰部 | 側面整件 | 側面腰部 |
| --- | ---: | ---: | ---: | ---: |
| 原材質匯入 | 9.97 | 23.41 | 12.46 | 27.78 |
| 只用近拍陰影設定 | 8.07 | 18.47 | 9.13 | 20.75 |
| 只用布摺反光 | 7.73 | 16.57 | 9.89 | 20.68 |
| 兩項都套用 | **5.13** | **9.42** | **5.64** | **11.09** |

![白棉印花上衣，正面與斜側面三欄對照](docs/fold-comparison.png)

另一次保留正面的主燈與網格副本，只將相機轉至斜側面，整件誤差為 6.16。Blender 分別實跑選取材質匯出與印花設定檔匯出，後者交付兩個材質、五項警告，包含疊加 Bump、Sheen 與 Standard 材質的背面顯示。舊的白棉造型調校版在正面及斜側面的整件誤差為 32.00 和 31.90。

**緞面肩褶**使用 07nene《泳装3》的網格、UV 與 PBR 貼圖，在 Blender 重建參考材質。這是另一件衣服，原包沒有作者的 .blend。固定主燈，讓鏡頭從 −32° 轉到 +32°，共取樣 41 次。Unity 的反光峰值約低 2.6–6.0%，兩條強度曲線的相關係數為 0.9997。亮帶中心的差異小於一個原始畫面像素。這項結果限於該肩褶、燈光和相機路徑。[逐角度量測 CSV](docs/shawl-track.csv)

## 用原創布樣跑一次

布樣用小型條紋貼圖與單一 Principled BSDF 示範材質傳遞。從此專案根目錄執行下列 PowerShell 指令。將第一行改成你的 Blender 路徑，並使用新的 demo 資料夾。

```powershell
$blender = 'C:\Program Files\Blender Foundation\Blender 5.2.1\blender.exe'
$root = (Get-Location).Path
& $blender -b --factory-startup --offline-mode --python-exit-code 3 --python "$root/examples/create_swatch.py" -- "$root/demo/swatch.blend"
& $blender -b --factory-startup --offline-mode "$root/demo/swatch.blend" --python-exit-code 3 --python "$root/Blender/export_wardrobe.py" -- export --config "$root/examples/swatch.json" --out "$root/demo/export"
```

1. 開啟 Unity 2022.3 的 Built-in Render Pipeline 專案，將此處的 `Unity/Assets/WardrobeBridge` 複製到專案的 `Assets` 下。
2. 選擇 **Tools → Wardrobe Bridge → Import Manifest...**，開啟 `demo/export/wardrobe_manifest.json`，再選擇 Assets 下的輸出資料夾。
3. 把產生的 `swatch/Materials/StripedCotton.mat` 拖到一個平面，從正面檢查條紋。範例預期會回報雙面顯示差異，因為 Unity Standard 會剔除背面。

要試自己的衣服，先複製 `examples/swatch.json`，將 `source` 換成 .blend 中的材質名稱，並選擇新的輸出目錄。`Blender/profiles/outfit83.config.json` 展示如何設定印花在圖集中的範圍。複雜程序節點、Bump 疊加與 Sheen 需要逐件檢查。緞面案例另用了專用的 Unity shader；上面的條紋匯入流程展示的是 Standard 材質。

## 比較自己的渲染結果

為每個視角準備同尺寸 PNG。例如正面需要 Blender 透明背景參考圖 `blender-front.png`、Unity 衣服為白色的輪廓遮罩 `mask-front.png`，以及候選畫面 `old-front.png`、`candidate-front.png`。側面將 front 換為 side。

```powershell
python -m pip install -r requirements.txt
python compare_renders.py ./render-pairs --views front side --candidates old candidate
```

比對器先檢查輪廓交集占聯集的比例。低於 95% 時會請你檢查鏡位與姿勢，通過後才計算內部像素誤差。這個分數適合比較固定視角的整體顏色；單一道摺痕的變化請另外看局部與轉鏡序列。

## 製作分工與環境

使用者提出跨引擎外觀需求、指定轉鏡時的摺痕高光判準，並參與視覺驗收。程式實作與批次量測由 Codex 協作完成。原案例的實測環境為 Windows、Blender 5.2.1 與 Unity 2022.3.22f1 Built-in。
