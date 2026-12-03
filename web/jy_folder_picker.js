// JYLoadImagesFromFolder - Directory Picker Widget
const { app } = window;

app.registerExtension({
    name: 'JYImageProcess.FolderPicker',
    async nodeCreated(node) {
        if (node.type === 'JYLoadImagesFromFolder') {
            const folderPathWidget = node.widgets?.find(w => w.name === 'folder_path');
            if (!folderPathWidget || !folderPathWidget.inputEl) return;

            const inputEl = folderPathWidget.inputEl;
            inputEl.placeholder = '点击右侧按钮选择文件夹或手动输入路径';

            const btn = document.createElement('button');
            btn.textContent = '📁 选择文件夹';
            btn.style.fontSize = '11px';
            btn.style.padding = '2px 6px';
            btn.style.marginLeft = '4px';
            btn.style.cursor = 'pointer';

            btn.onclick = () => {
                const input = document.createElement('input');
                input.type = 'file';
                input.style.display = 'none';
                input.setAttribute('webkitdirectory', '');
                input.setAttribute('directory', '');
                document.body.appendChild(input);
                input.onchange = (e) => {
                    const files = e.target.files;
                    if (files && files.length > 0) {
                        const first = files[0];
                        const rel = first.webkitRelativePath || '';
                        if (rel.includes('/')) {
                            const folderName = rel.split('/')[0];
                            if (!inputEl.value || !inputEl.value.startsWith('/')) {
                                inputEl.value = folderName;
                            }
                        } else {
                            if (!inputEl.value) inputEl.value = first.name;
                        }
                        if (folderPathWidget.callback) folderPathWidget.callback(inputEl.value);
                    }
                    document.body.removeChild(input);
                };
                input.click();
            };

            if (folderPathWidget.element) {
                folderPathWidget.element.appendChild(btn);
            }
        }
    }
});
