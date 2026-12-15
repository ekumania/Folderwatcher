# สร้างไฟล์ข้อมูลเวอร์ชันสำหรับ PyInstaller (แสดงใน Properties > Details ของ FolderWatch.exe)
from folderwatch import APP_NAME, __version__

nums = [int(x) for x in __version__.split(".")] + [0, 0, 0]
v = tuple(nums[:4])
print(f"""VSVersionInfo(
  ffi=FixedFileInfo(filevers={v}, prodvers={v}, mask=0x3f, flags=0x0, OS=0x40004, fileType=0x1, subtype=0x0, date=(0, 0)),
  kids=[
    StringFileInfo([StringTable('040904B0', [
      StringStruct('FileDescription', '{APP_NAME} - ติดตามความเคลื่อนไหวไฟล์ในโฟลเดอร์'),
      StringStruct('FileVersion', '{__version__}'),
      StringStruct('ProductName', '{APP_NAME}'),
      StringStruct('ProductVersion', '{__version__}'),
      StringStruct('OriginalFilename', 'FolderWatch.exe')])]),
    VarFileInfo([VarStruct('Translation', [1033, 1200])])
  ]
)""")
