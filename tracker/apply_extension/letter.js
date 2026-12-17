// A text-only Office Open XML document. No HTML, external links or remote converter.
function letterDocument(text) {
  const paragraphs = text.split(/\r\n?|\n/).map(line => {
    const escaped = line.replaceAll('&', '&amp;').replaceAll('<', '&lt;').replaceAll('>', '&gt;');
    return `<w:p><w:pPr><w:spacing w:after="0" w:line="270"/></w:pPr><w:r>
      <w:rPr><w:rFonts w:ascii="Calibri" w:hAnsi="Calibri"/><w:sz w:val="22"/></w:rPr>
      <w:t xml:space="preserve">${escaped}</w:t></w:r></w:p>`;
  });
  return storedZip({
    '[Content_Types].xml': `<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">
      <Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>
      <Override PartName="/word/document.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/>
      </Types>`,
    '_rels/.rels': `<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">
      <Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="word/document.xml"/>
      </Relationships>`,
    'word/document.xml': `<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">
      <w:body>${paragraphs.join('')}<w:sectPr><w:pgSz w:w="11906" w:h="16838"/>
      <w:pgMar w:top="1200" w:right="1300" w:bottom="1200" w:left="1300" w:header="720" w:footer="720" w:gutter="0"/>
      </w:sectPr></w:body></w:document>`,
  });
}

// ZIP STORE for the three fixed parts above, with little-endian headers and CRC32.
function storedZip(parts) {
  const word = n => String.fromCharCode(n & 255, (n >>> 8) & 255);
  const dword = n => word(n) + word(n >>> 16);
  let files = '', directory = '';
  for (const [name, xml] of Object.entries(parts)) {
    let crc = -1, content = '';
    for (const byte of new TextEncoder().encode(xml)) {
      content += String.fromCharCode(byte);
      crc ^= byte;
      for (let i = 0; i < 8; i++) crc = (crc >>> 1) ^ ((crc & 1) ? 0xedb88320 : 0);
    }
    const header = word(20) + word(0) + word(0) + word(0) + word(33) + dword(~crc) +
      dword(content.length) + dword(content.length) + word(name.length) + word(0);
    directory += 'PK\x01\x02' + word(20) + header + word(0) + word(0) + word(0) +
      dword(0) + dword(files.length) + name;
    files += 'PK\x03\x04' + header + name + content;
  }
  const count = word(Object.keys(parts).length);
  return btoa(files + directory + 'PK\x05\x06' + dword(0) + count + count +
    dword(directory.length) + dword(files.length) + word(0));
}
