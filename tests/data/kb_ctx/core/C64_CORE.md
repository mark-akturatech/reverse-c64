# C64 core sheet (test KB)

## Memory map (pages)

$0000-$03FF  (many small records: rc64 kb addr)
$0400-$04FF Screen RAM first page used as relocation target
$0500-$9FFF  (many small records: rc64 kb addr)
$A000-$BFFF BASIC ROM / cartridge ROMH area
$C000-$CFFF  (many small records: rc64 kb addr)
$D000-$DFFF I/O, character ROM and RAM under I/O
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
$D011 SCROLY [rw] VIC control register 1
$D012 RASTER [rw] VIC raster counter / raster compare
$D016 SCROLX [rw] VIC control register 2 (horizontal fine scroll, 38/40 columns, multicolor)
$D018 VMCSB [rw] VIC-II memory control register (screen and charset/bitmap pointers)
$D019 VICIRQ [rw] VIC interrupt request (latch) register
$D01A IRQMASK [rw] VIC interrupt enable (mask) register
$D020 EXTCOL [rw] Border colour register
$D021 BGCOL0 [rw] Background colour 0
$D400 FRELO1 [rw] Voice 1 frequency low
$D401 FREHI1 [rw] Voice 1 frequency high
$D404 VCREG1 [rw] SID voice 1 control register
$D405 ATDCY1 [w] Voice 1 attack/decay
$D406 SUREL1 [w] Voice 1 sustain/release
$D418 SIGVOL [w] SID volume and filter mode select
$DC01 CIAPRB [rw] CIA1 data port B (keyboard rows, joystick 1)
$DC0D CIAICR [rw] CIA1 interrupt control register
$DD00 CI2PRA [rw] CIA2 data port A: VIC bank select, IEC serial bus, RS-232 TXD
$DD0D CI2ICR [rw] CIA 2 interrupt control register

## KERNAL jump table

$FFD2 CHROUT: KERNAL output a character. A = byte (PETSCII for screen/printer); JSR only; needs about 8 bytes of stack. A, X and Y are preserved; carry set on return = output error.
$FFE4 GETIN: Get a character. A = char, 0 if none

## Signals in code

banking-01: LDA #$35 / STA $01 then STA $FFFE/$FFFF: ROM-less IRQ setup. $36: program uses $A000-$BFFF as RAM but keeps KERNAL.
decrunching: SEI; INC $01 or LDA #$34/STA $01, then a copy loop to $0100/$00xx followed by a JMP there: SFX depacker relocation.
illegal-opcodes: Bytes in the $x3/$x7/$xF/$xB columns, $9C/$9E/$9B/$BB, or odd NOPs ($1A, $80, $04, $0C, $1C...) in live code: illegal opcode use, so
irq-handling: SEI; LDA #<x/STA $0314; LDA #>x/STA $0315; ... CLI = installing a KERNAL-vectored IRQ.
raster-irq: SEI; LDA #$7F; STA $DC0D (and $DD0D); LDA #$01; STA $D01A; writes to $D012 and $D011 AND #$7F; vector store to $0314 or $FFFE; CLI: raster
raster-timing: BIT/LDA $D011 then BPL/BMI *-3 back-to-back: frame sync to line 256 or line 0.
sid-music-players: JSR $xx03 inside a raster IRQ followed by JMP $EA31/$EA81, with a matching LDA #n / JSR $xx00 at setup: music init/play pair.
sid-registers: Loop STA $D400,X from X=$18 (or $1B/$1C) down to 0: SID init/silence routine.
