# C64 core sheet

## Memory map (pages)

$0000-$00FF Zero page
$0100-$01FF Microprocessor stack area
$0200-$03FF  (many small records: rc64 kb addr)
$0400-$04FF Screen RAM first page used as relocation target
$0500-$06FF Video matrix: 25 lines by 40 columns
$0700-$07FF Video screen memory area
$0800-$0FFF BASIC program text area
$1000-$1FFF Character ROM image seen by VIC in bank 0
$2000-$7FFF BASIC program text area
$8000-$8FFF Cartridge ROML window / RAM
$9000-$9FFF Character ROM image for VIC in bank 2
$A000-$A1FF BASIC ROM / cartridge ROMH area
$A200-$A2FF BASIC error message texts
$A300-$BFFF BASIC ROM / cartridge ROMH area
$C000-$C5FF lib3d fast-multiply tables
$C600-$CFFF 4K free RAM
$D000-$D0FF I/O, character ROM and RAM under I/O
$D100-$D1FF VIC-II register images
$D200-$D3FF SuperCPU reserved RAM
$D400-$D4FF I/O, character ROM and RAM under I/O
$D500-$D7FF SID register images (upper)
$D800-$DAFF Color RAM
$DB00-$DBFF Color RAM
$DC00-$DCFF CIA #1 register images
$DD00-$DDFF I/O, character ROM and RAM under I/O
$DE00-$DEFF I/O1 expansion area
$DF00-$DFFF I/O2 expansion area
$E000-$FFFF KERNAL ROM area

## $01 configurations (areas as the CPU reads them)

$01 bits %000 game 0 exrom 0: $8000 ram, $A000 ram, $D000 ram, $E000 ram
$01 bits %001 game 0 exrom 0: $8000 ram, $A000 ram, $D000 charrom, $E000 ram
$01 bits %010 game 0 exrom 0: $8000 ram, $A000 romh, $D000 charrom, $E000 kernal
$01 bits %011 game 0 exrom 0: $8000 roml, $A000 romh, $D000 charrom, $E000 kernal
$01 bits %100 game 0 exrom 0: $8000 ram, $A000 ram, $D000 ram, $E000 ram
$01 bits %101 game 0 exrom 0: $8000 ram, $A000 ram, $D000 io, $E000 ram
$01 bits %110 game 0 exrom 0: $8000 ram, $A000 romh, $D000 io, $E000 kernal
$01 bits %111 game 0 exrom 0: $8000 roml, $A000 romh, $D000 io, $E000 kernal
$01 bits %000 game 1 exrom 0: $8000 ram, $A000 ram, $D000 ram, $E000 ram
$01 bits %001 game 1 exrom 0: $8000 ram, $A000 ram, $D000 charrom, $E000 ram
$01 bits %010 game 1 exrom 0: $8000 ram, $A000 ram, $D000 charrom, $E000 kernal
$01 bits %011 game 1 exrom 0: $8000 roml, $A000 basic, $D000 charrom, $E000 kernal
$01 bits %100 game 1 exrom 0: $8000 ram, $A000 ram, $D000 ram, $E000 ram
$01 bits %101 game 1 exrom 0: $8000 ram, $A000 ram, $D000 io, $E000 ram
$01 bits %110 game 1 exrom 0: $8000 ram, $A000 ram, $D000 io, $E000 kernal
$01 bits %111 game 1 exrom 0: $8000 roml, $A000 basic, $D000 io, $E000 kernal
$01 bits %000 game 0 exrom 1: $8000 roml, $A000 open, $D000 io, $E000 romh
$01 bits %001 game 0 exrom 1: $8000 roml, $A000 open, $D000 io, $E000 romh
$01 bits %010 game 0 exrom 1: $8000 roml, $A000 open, $D000 io, $E000 romh
$01 bits %011 game 0 exrom 1: $8000 roml, $A000 open, $D000 io, $E000 romh
$01 bits %100 game 0 exrom 1: $8000 roml, $A000 open, $D000 io, $E000 romh
$01 bits %101 game 0 exrom 1: $8000 roml, $A000 open, $D000 io, $E000 romh
$01 bits %110 game 0 exrom 1: $8000 roml, $A000 open, $D000 io, $E000 romh
$01 bits %111 game 0 exrom 1: $8000 roml, $A000 open, $D000 io, $E000 romh
$01 bits %000 game 1 exrom 1: $8000 ram, $A000 ram, $D000 ram, $E000 ram
$01 bits %001 game 1 exrom 1: $8000 ram, $A000 ram, $D000 charrom, $E000 ram
$01 bits %010 game 1 exrom 1: $8000 ram, $A000 ram, $D000 charrom, $E000 kernal
$01 bits %011 game 1 exrom 1: $8000 ram, $A000 basic, $D000 charrom, $E000 kernal
$01 bits %100 game 1 exrom 1: $8000 ram, $A000 ram, $D000 ram, $E000 ram
$01 bits %101 game 1 exrom 1: $8000 ram, $A000 ram, $D000 io, $E000 ram
$01 bits %110 game 1 exrom 1: $8000 ram, $A000 ram, $D000 io, $E000 kernal
$01 bits %111 game 1 exrom 1: $8000 ram, $A000 basic, $D000 io, $E000 kernal

## Chip registers

$D000 SP0X [rw] Sprite 0 X position (low byte)
$D001 SP0Y [rw] Sprite 0 vertical position
$D002 SP1X [rw] Sprite 1 X position (low byte)
$D003 SP1Y [rw] Sprite 1 Y position
$D004 SP2X [rw] Sprite 2 X position (low byte)
$D005 SP2Y [rw] Sprite 2 Y position
$D006 SP3X [rw] Sprite 3 X position (low byte)
$D007 SP3Y [-] Sprite 3 Y position
$D008 SP4X [rw] Sprite 4 X position (low byte)
$D009 SP4Y [rw] Sprite 4 Y position
$D00A SP5X [-] Sprite 5 X position
$D00B SP5Y [rw] Sprite 5 Y position
$D00C SP6X [rw] Sprite 6 X position
$D00D SP6Y [rw] Sprite 6 Y position
$D00E SP7X [rw] Sprite 7 X position
$D00F SP7Y [-] Sprite 7 Y position
$D010 MSIGX [rw] Sprites 0-7 X position bit 8
$D011 SCROLY [rw] VIC control register 1
$D012 RASTER [rw] VIC raster counter / raster compare
$D013 LPENX [rw] Light pen X position
$D014 LPENY [-] Light pen Y position
$D015 SPENA [rw] Sprite enable register
$D016 SCROLX [rw] VIC control register 2 (horizontal fine scroll, 38/40 columns, multicolor)
$D017 YXPAND [rw] Sprite vertical expansion register
$D018 VMCSB [rw] VIC-II memory control register (screen and charset/bitmap pointers)
$D019 VICIRQ [rw] VIC interrupt request (latch) register
$D01A IRQMASK [rw] VIC interrupt enable (mask) register
$D01B SPBGPR [rw] Sprite to foreground display priority
$D01C SPMC [rw] Sprite multicolor select
$D01D XXPAND [rw] Sprite horizontal expansion register
$D01E SPSPCL [rw] Sprite-to-sprite collision register
$D01F SPBGCL [rw] Sprite to foreground collision register
$D020 EXTCOL [rw] Border colour register
$D021 BGCOL0 [rw] Background colour 0
$D022 BGCOL1 [rw] Background color 1
$D023 BGCOL2 [-] Background color 2
$D024 BGCOL3 [-] Background color 3
$D025 SPMC0 [-] Sprite multicolor 0
$D026 SPMC1 [-] Sprite multicolor 1
$D027 SP0COL [rw] Sprite 0 colour register
$D028 SP1COL [rw] Sprite 1 color
$D029 SP2COL [rw] Sprite 2 color
$D02A SP3COL [-] Sprite 3 color
$D02B SP4COL [rw] Sprite 4 color
$D02C SP5COL [rw] Sprite 5 color
$D02D SP6COL [rw] Sprite 6 color
$D02E SP7COL [rw] Sprite 7 color
$D400 FRELO1 [rw] Voice 1 frequency low
$D401 FREHI1 [rw] Voice 1 frequency high
$D402 PWLO1 [w] Voice 1 pulse width low
$D403 PWHI1 [w] Voice 1 pulse width high
$D404 VCREG1 [rw] SID voice 1 control register
$D405 ATDCY1 [w] Voice 1 attack/decay
$D406 SUREL1 [w] Voice 1 sustain/release
$D408 FREHI2 [w] Voice 2 frequency high
$D409 PWLO2 [w] Voice 2 pulse width low
$D40A PWHI2 [w] Voice 2 pulse width high
$D40B VCREG2 [w] Voice 2 control register
$D40C ATDCY2 [w] Voice 2 attack/decay
$D40D SUREL2 [w] Voice 2 sustain/release
$D40E FRELO3 [w] Voice 3 frequency low byte
$D40F FREHI3 [w] Voice 3 frequency high byte
$D410 PWLO3 [w] Voice 3 pulse width low
$D411 PWHI3 [w] Voice 3 pulse width high
$D412 VCREG3 [rw] SID voice 3 control register
$D413 ATDCY3 [w] Voice 3 attack/decay
$D414 SUREL3 [w] Voice 3 sustain/release
$D415 CUTLO [w] Filter cutoff low
$D416 CUTHI [w] Filter cutoff high byte
$D417 RESON [w] SID filter resonance and voice routing
$D418 SIGVOL [w] SID volume and filter mode select
$D419 POTX [r] Paddle X (paddle 1 or 3)
$D41A POTY [r] Paddle Y (paddle 2 or 4)
$D41B RANDOM [rw] Oscillator 3 output / random number generator
$D41C ENV3 [rw] Voice 3 envelope output
$DC00 CIAPRA [rw] CIA1 data port A: keyboard column select / joystick 2
$DC01 CIAPRB [rw] CIA1 data port B (keyboard rows, joystick 1)
$DC02 CIDDRA [rw] CIA1 data direction register A
$DC03 CIDDRB [rw] CIA1 data direction register B
$DC04 TIMALO [rw] CIA1 timer A low byte
$DC05 TIMAHI [rw] CIA1 Timer A high byte
$DC06 TIMBLO [rw] CIA1 Timer B low byte
$DC07 TIMBHI [rw] CIA1 Timer B high byte
$DC08 TODTEN [rw] CIA1 TOD tenths of seconds
$DC09 TODSEC [-] CIA1 TOD seconds
$DC0A TODMIN [-] CIA1 TOD minutes
$DC0B TODHRS [rw] CIA1 TOD hours
$DC0C CIASDR [rw] CIA1 serial data register
$DC0D CIAICR [rw] CIA1 interrupt control register
$DC0E CIACRA [rw] CIA1 Control Register A
$DC0F CIACRB [rw] CIA1 control register B
$DD00 CI2PRA [rw] CIA2 data port A: VIC bank select, IEC serial bus, RS-232 TXD
$DD01 CI2PRB [rw] CIA 2 data port B (user port PB0-PB7)
$DD02 C2DDRA [-] CIA2 data direction register A
$DD03 C2DDRB [-] CIA2 data direction register B
$DD04 TI2ALO [rw] CIA2 Timer A low byte
$DD05 TI2AHI [-] CIA2 Timer A high byte
$DD06 TI2BLO [rw] CIA2 Timer B low byte
$DD07 TI2BHI [rw] CIA2 Timer B high byte
$DD08 TO2TEN [-] CIA2 TOD tenths of seconds
$DD09 TO2SEC [-] CIA2 TOD seconds
$DD0A TO2MIN [-] CIA2 TOD minutes
$DD0B TO2HRS [-] CIA2 TOD hours
$DD0C CI2SDR [-] CIA2 serial data register
$DD0D CI2ICR [rw] CIA 2 interrupt control register
$DD0E CI2CRA [rw] CIA2 Control Register A
$DD0F CI2CRB [-] CIA2 control register B

## KERNAL jump table

$FF81 CINT: KERNAL jump table start / CINT.
$FF84 IOINIT: Initialize I/O devices.
$FF87 RAMTAS: Initialize RAM, tape buffer, screen.
$FF8A RESTOR: Restore default I/O vectors.
$FF8D VECTOR: Read/set vector table. C=0: copy buffer at X/Y into the vectors. C=1: copy vectors to buffer at (X=lo,Y=hi).
$FF90 SETMSG: Set KERNAL message flag.
$FF93 SECOND: Send secondary address after LISTEN.
$FF96 TKSA: Send secondary address after TALK.
$FF99 MEMTOP: Read/set top of memory. C=0: set from X/Y. C=1: pointer in X/Y.
$FF9C MEMBOT: Read/set bottom of memory. C=0: set from X/Y. C=1: pointer in X/Y.
$FF9F SCNKEY: Scan keyboard.
$FFA2 SETTMO: Set IEEE/serial timeout flag.
$FFA5 ACPTR: Input byte from serial bus.
$FFA8 CIOUT: Output byte to serial bus. A = byte; carry set on error
$FFAB UNTLK: Command serial bus device to UNTALK.
$FFAE UNLSN: Command serial bus device to UNLISTEN.
$FFB1 LISTEN: Command serial bus device to LISTEN. A = device number; A changed
$FFB4 TALK: Command serial bus device to TALK. A = device number
$FFB7 READST: Read I/O status word. A = status; 0 = ok
$FFBA SETLFS: Set logical file parameters. A=logical file number, X=device number, Y=secondary address ($FF = none). A, X, Y preserved. Jumps to $FE00.
$FFBD SETNAM: Set filename parameters. A=filename length (0 = none), X/Y=low/high address of the name; no return values
$FFC0 OPEN: KERNAL OPEN: open a logical file. JSR $FFC0 after SETLFS and SETNAM; no register inputs
$FFC3 CLOSE: Close a logical file. A = logical file number (same as at OPEN)
$FFC6 CHKIN: Define input channel. Call with X = logical file number (must be OPEN; JSR $FFC6). Returns carry set and A = error code on failure; clobbers A, X. ST ($90) signals EOF/error afterwards.
$FFC9 CHKOUT: KERNAL: define output channel. Call with JSR; X = logical file number. Returns carry set and A = error code on failure. Clobbers A, X; needs about 4+ stack bytes.
$FFCC CLRCHN: Restore default I/O devices.
$FFCF CHRIN: Input a character. A = byte; check READST for EOF/errors
$FFD2 CHROUT: KERNAL output a character. A = byte (PETSCII for screen/printer); JSR only; needs about 8 bytes of stack. A, X and Y are preserved; carry set on return = output error.
$FFD5 LOAD: KERNAL LOAD / VERIFY from device. JSR $FFD5 with A=0 load or A=1 verify; X/Y = target address (used only when secondary address is 0).
$FFD8 SAVE: Save to a device. A = ZP pointer offset, X/Y = end+1 C=1 on error, A = error code (5,8,9; 0 on STOP)
$FFDB SETTIM: Set the software clock. Y = high, X = middle, A = low byte (see conflicts)
$FFDE RDTIM: Read the software clock. Y = high ($A0), X = middle ($A1), A = low ($A2)
$FFE1 STOP: Check the STOP key. Z=1 pressed; else A = last keyboard row value (test other keys), X changed
$FFE4 GETIN: Get a character. A = char, 0 if none
$FFE7 CLALL: Close all files.
$FFEA UDTIM: Update the software clock.
$FFED SCREEN: Read number of screen rows and columns. X = 40 columns, Y = 25 rows
$FFF0 PLOT: Read/set cursor position. carry clear: X=row, Y=column carry set: X=row, Y=column
$FFF3 IOBASE: Read base address of I/O devices. X = $00, Y = $DC

## Signals in code

banking-01: LDA #$35 / STA $01 then STA $FFFE/$FFFF: ROM-less IRQ setup. $36: program uses $A000-$BFFF as RAM but keeps KERNAL.
basic-internals: Stores to $0300-$030B (esp. $0308, $030A, $0304, $0306) = BASIC extension or error trap; a fallback JMP $A7E4/$A7E7/$AE86/$E38B confi
bitmap-graphics: LDA #$3B / STA $D011 plus LDA #$18 / STA $D018 (and $D016 $08 or $18): bitmap mode init.
cartridge-exrom-game: $C3 $C2 $CD $38 $30 at offset 4 of a ROM/RAM block at $8000 = autostart cart header; first two words are cold and warm entry poi
charsets: LDA $01 / AND #$FB / STA $01 (or LDA #$33/$32/$31 STA $01) then LDA $D000,x / LDA ($FB),y loops with SEI: char ROM copy or glyph read.
chip-revisions: Startup code reading $D41B after setting $D40F/$D412: SID 6581/8580 detection; later branches pick filter tables or digi method.
cia-serial-port: Write to $DC0C/$DD0C with Timer A running and CRA bit 6 set: hardware serial send.
cia-timers: LDA #$7F / STA $DC0D / STA $DD0D / LDA $DC0D / LDA $DD0D: kill and ack all CIA interrupts, usually before installing a raster IRQ.
digi-samples: Timer IRQ/NMI that does LDA (ptr),Y / LSR x4 or AND #$0F / ORA #$10 / STA $D418 and bumps a 16-bit pointer: 4-bit digi player.
fastloaders: Repeated $FFB1 LISTEN / $FF93 SECOND $6F / $FFA8 CIOUT 'M-W',lo,hi,$20 + data, $FFAE UNLSN: drive-code upload before a fastloader. Look f
fli: Table of 8 repeating values $38-$3F (or $18-$1F, $78-$7F, $3C..$3B) written to $D011 once per raster line.
floating-point: LDA #<x / LDY #>x / JSR $BBA2 ... LDX #<y / LDY #>y / JSR $BBD4: program uses BASIC float maths; label the 5-byte operands as floats.
geos: Program loaded at $0400 whose code fills $02-$21 then JSRs $C1xx/$C2xx: GEOS application, not KERNAL code.
iec-bus: LDA $DD00 / CMP $DD00 / BNE loop then ASL (DATA->C, CLK->N): KERNAL DEBPIA ($EEA9) style debounced bus read.
input-handling: LDA $C6 / BEQ then LDA $0277: direct queue polling bypassing GETIN; writes to $0277.. plus $C6 = keyboard stuffing (auto-run or dynami
irq-handling: SEI; LDA #<x/STA $0314; LDA #>x/STA $0315; ... CLI = installing a KERNAL-vectored IRQ.
irq-loaders: Long table written to the drive with M-W ($4D,$2D,$57) 32-byte chunks then M-E: drive code upload.
kernal-api: JSR $FFBA, $FFBD, $FFC0 in sequence = file open; then $FFC6/$FFC9, a $FFCF/$FFD2 loop with $FFB7 checks, $FFCC and $FFC3.
kernal-io: JSR $FFBD, $FFBA, $FFC0/$FFD5/$FFD8 in that order: file open, load or save; the X loaded before $FFBA (often from $BA) is the device.
keyboard-matrix: STA $DC00 of a column mask then LDA/AND/CMP $DC01: custom key scan, bypassing KERNAL (often with CIA1 IRQ off).
nmi: STA $0318/$0319 or $FFFA/$FFFB pointing at a lone $40 means RESTORE is being disabled.
pal-ntsc: Loop reading $D011 bit 7 and $D012 with CMP #$20 or AND #$03 at boot: PAL/NTSC detection; the result then drives code patching.
random-numbers: ASL/EOR #$1D (or LSR, BCC, EOR #$B8) on one byte: 8-bit LFSR. Extra BEQ before the ASL and after it: full-period 0/$80 variant.
raster-irq: SEI; LDA #$7F; STA $DC0D (and $DD0D); LDA #$01; STA $D01A; writes to $D012 and $D011 AND #$7F; vector store to $0314 or $FFFE; CLI: raster
reu: Write to $DF01 with $90/$91 etc: DMA start; $DF02-$DF08 stores precede it.
rs232: Stores to $0293-$0294 then OPEN of device 2: RS-232 setup.
screen-editor: LDA $D1/$D2 with LDY $D3, or STA ($D1),Y with ($F3),Y: program writes at the KERNAL cursor.
screen-modes: ORA #$20 / AND #$DF on $D011 = bitmap on/off; ORA #$40 / AND #$BF = ECM on/off; ORA #$10 / AND #$EF on $D016 = multicolor on/off.
sid-music-players: JSR $xx03 inside a raster IRQ followed by JMP $EA31/$EA81, with a matching LDA #n / JSR $xx00 at setup: music init/play pair.
sid-registers: Loop STA $D400,X from X=$18 (or $1B/$1C) down to 0: SID init/silence routine.
sprite-multiplexing: STA $D001 (bytes $8D $01 $D0) or $D001,X in IRQ code: search these to find a multiplexer.
sprites: Stores to $07F8-$07FF or screen+$3F8 select sprite frames; incrementing them with wrap is animation.
stable-raster: INC $D012 + new vector + TSX + CLI followed by a long run of $EA (NOP) bytes: IRQ1 of a double IRQ.
tape: LDA $01 / EOR #$08 / STA $01 in a timed loop = tape saver writing pulses.
vectors: Stores to $0314/$0315 = IRQ handler install (raster or timer); $0316 = BRK trap; $0318/$0319 = NMI/RESTORE handling.
vic-banks: LDA $DD00 / AND #$FC / ORA #n / STA $DD00: VIC bank switch; bank = 3 - n.
