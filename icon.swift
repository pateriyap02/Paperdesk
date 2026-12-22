import AppKit
for n in [16,32,128,256,512] {
  for scale in [1,2] {
    let size = CGFloat(n*scale)
    let rep = NSBitmapImageRep(bitmapDataPlanes:nil,pixelsWide:Int(size),pixelsHigh:Int(size),bitsPerSample:8,samplesPerPixel:4,hasAlpha:true,isPlanar:false,colorSpaceName:.deviceRGB,bytesPerRow:0,bitsPerPixel:0)!
    NSGraphicsContext.current = NSGraphicsContext(bitmapImageRep:rep)!
    let c = NSGraphicsContext.current!.cgContext
    c.scaleBy(x:size/100,y:size/100)
    let box = NSBezierPath(roundedRect:NSRect(x:5,y:5,width:90,height:90),xRadius:23,yRadius:23)
    NSGradient(starting:NSColor(srgbRed:0.14,green:0.19,blue:0.21,alpha:1),ending:NSColor(srgbRed:0.04,green:0.05,blue:0.08,alpha:1))!.draw(in:box,angle:-80)
    NSColor(white:1,alpha:0.2).setStroke()
    box.lineWidth=0.7
    box.stroke()
    for j in 0...2 {
      let x = CGFloat(19+18*j), dy = CGFloat(11*j)
      let p = NSBezierPath()
      p.move(to:.init(x:x,y:25+dy))
      p.line(to:.init(x:x+14,y:25+dy))
      p.line(to:.init(x:x+24,y:53+dy))
      p.line(to:.init(x:x+10,y:53+dy))
      p.close()
      NSColor(srgbRed:0.23,green:0.9,blue:0.73,alpha:0.58+0.21*CGFloat(j)).setFill()
      p.fill()
    }
    let filename = ".build/Paperdesk.iconset/icon_\(n)x\(n)"+(scale==2 ? "@2x" : "")+".png"
    try rep.representation(using:.png,properties:[:])!.write(to:URL(fileURLWithPath:filename))
  }
}
